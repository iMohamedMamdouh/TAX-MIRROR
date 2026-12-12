import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api, AUDIT_LABEL, fmtDate, StaffError,
  type ApproveResult, type AuditRow, type Draft, type DraftDetail, type FigureStatus, type UpdateTarget,
  type WatchedDoc, type WatchReport,
} from './api'
import { btnGhost, btnPrimary, Card, ErrorNote, input } from './ui'

const FIG_LABEL: Record<FigureStatus, string> = {
  in_source: 'موجود في النص الرسمي', ocr_only: 'في نص OCR فقط — راجعه', not_in_source: 'غير موجود في النص — راجعه',
}
const FIG_CHIP: Record<FigureStatus, string> = {
  in_source: 'bg-emerald-50 text-emerald-800 ring-emerald-300',
  ocr_only: 'bg-amber-50 text-amber-900 ring-amber-300',
  not_in_source: 'bg-red-50 text-red-800 ring-red-300',
}
const PROPOSER: Record<Draft['proposed_by'], string> = {
  llm: 'اقترحها النموذج اللغوي — مسودة فقط', copy: 'نسخة من الإصدار الحالي للتعديل اليدوي', template: 'من قالب الباحث',
}
const STATUS_AR: Record<Draft['status'], string> = { draft: 'مسودة', approved: 'معتمدة', rejected: 'مرفوضة' }

const pretty = (v: unknown) => JSON.stringify(v, null, 2)
const short = (v: unknown) => (v === undefined || v === null ? '—' : typeof v === 'string' ? v : JSON.stringify(v))
const secs = (ms: number) => `${(ms / 1000).toFixed(1)} ث`

// ---------------------------------------------------------------- side-by-side line diff (LCS)
type Row = { left: string | null; right: string | null; kind: 'same' | 'changed' | 'added' | 'removed' }

function lineDiff(a: string[], b: string[]): Row[] {
  const n = a.length, m = b.length
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1))
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
  const ops: Row[] = []
  let i = 0, j = 0
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { ops.push({ left: a[i++], right: b[j++], kind: 'same' }) }
    else if (j < m && (i >= n || dp[i][j + 1] >= dp[i + 1][j])) { ops.push({ left: null, right: b[j++], kind: 'added' }) }
    else { ops.push({ left: a[i++], right: null, kind: 'removed' }) }
  }
  // pair a run of removed lines with the following run of added lines as "changed"
  const out: Row[] = []
  for (let k = 0; k < ops.length; k++) {
    if (ops[k].kind !== 'removed') { out.push(ops[k]); continue }
    const rem: Row[] = []
    while (k < ops.length && ops[k].kind === 'removed') rem.push(ops[k++])
    const add: Row[] = []
    while (k < ops.length && ops[k].kind === 'added') add.push(ops[k++])
    k--
    for (let x = 0; x < Math.max(rem.length, add.length); x++) {
      const l = rem[x]?.left ?? null, r = add[x]?.right ?? null
      out.push({ left: l, right: r, kind: l !== null && r !== null ? 'changed' : l !== null ? 'removed' : 'added' })
    }
  }
  return out
}

// Bookkeeping fields always differ between a published version and a draft; they are not part of the change.
const BOOKKEEPING = new Set(['version', 'status', 'reviewed_by', 'reviewed_at'])
const strip = (v: unknown) => v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.entries(v as Record<string, unknown>).filter(([k]) => !BOOKKEEPING.has(k))) : v

function SideBySide({ base, draft }: { base: unknown; draft: unknown }) {
  const rows = useMemo(() => lineDiff(base ? pretty(strip(base)).split('\n') : [], pretty(strip(draft)).split('\n')), [base, draft])
  const [all, setAll] = useState(false)
  const shown = all ? rows : rows.filter((r, i) => r.kind !== 'same' || rows.slice(Math.max(0, i - 2), i + 3).some((x) => x.kind !== 'same'))
  const cell = (text: string | null, kind: Row['kind'], side: 'l' | 'r') => {
    const bg = kind === 'same' ? '' : kind === 'changed' ? (side === 'l' ? 'bg-red-50' : 'bg-emerald-50')
      : kind === 'removed' ? (side === 'l' ? 'bg-red-50' : '') : (side === 'r' ? 'bg-emerald-50' : '')
    return <td className={`align-top px-2 py-0.5 whitespace-pre-wrap break-all font-mono text-xs ${bg}`}>{text ?? ''}</td>
  }
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <p className="text-xs text-slate-600">{all ? 'كل الأسطر' : 'الأسطر المتغيرة وما حولها فقط'}</p>
        <button type="button" className="text-sm underline min-h-11" onClick={() => setAll(!all)}>{all ? 'إظهار التغييرات فقط' : 'إظهار الكل'}</button>
      </div>
      <div className="overflow-auto max-h-[28rem] rounded-xl ring-1 ring-slate-200" dir="ltr">
        <table className="w-full table-fixed">
          <thead className="sticky top-0 bg-slate-100 text-xs">
            <tr><th className="px-2 py-1 text-left w-1/2">الإصدار المنشور الحالي</th><th className="px-2 py-1 text-left w-1/2">المسودة</th></tr>
          </thead>
          <tbody>
            {shown.map((r, i) => <tr key={i} className="border-t border-slate-100">{cell(r.left, r.kind, 'l')}{cell(r.right, r.kind, 'r')}</tr>)}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- source text with figures highlighted
function SourceText({ detail }: { detail: DraftDetail }) {
  const src = detail.source!
  const used = new Set(detail.validation.figures.map((f) => f.value))
  const raws = [...new Set(src.figures.map((f) => f.raw))].sort((a, b) => b.length - a.length)
  const byRaw = new Map(src.figures.map((f) => [f.raw, f]))
  const parts = useMemo(() => {
    if (!raws.length) return [src.text]
    const re = new RegExp(`(${raws.map((r) => r.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'g')
    return src.text.split(re)
  }, [src.text, raws])
  // Arabic-Indic digits in the text are matched after conversion on the server; show ASCII raws as-is.
  return (
    <div className="space-y-2">
      <p className="text-sm">
        <span className="font-semibold">{src.title}</span>
        {src.url && <> · <a href={src.url} target="_blank" rel="noreferrer" className="underline" dir="ltr">{src.url}</a></>}
        {' '}· <bdi dir="ltr" className="font-mono text-xs">{src.source_id}</bdi>
      </p>
      {!src.numbers_reliable && (
        <p className="rounded-xl bg-amber-50 ring-1 ring-amber-300 px-3 py-2 text-sm text-amber-900">
          النص مستخرج بـ OCR: الأرقام غير موثوقة، لا تُعتمد إلا بعد مطابقتها بالأصل.
        </p>
      )}
      <p className="text-xs text-slate-600">
        <mark className="bg-emerald-200 rounded px-1">مستخدم في المسودة</mark>{' '}
        <mark className="bg-yellow-100 rounded px-1">تاريخ/رقم آخر في النص</mark>
      </p>
      <div dir="rtl" className="max-h-80 overflow-auto rounded-xl ring-1 ring-slate-200 p-3 text-sm leading-loose whitespace-pre-wrap">
        {parts.map((p, i) => {
          const f = byRaw.get(p)
          if (!f) return <span key={i}>{p}</span>
          return <mark key={i} className={`rounded px-0.5 ${used.has(f.value) ? 'bg-emerald-200' : 'bg-yellow-100'}`} title={`${f.kind}: ${f.value}`}>{p}</mark>
        })}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- import form
function ImportForm({ targets, onDone }: { targets: UpdateTarget[]; onDone: (d: DraftDetail, ms: number) => void }) {
  const [mode, setMode] = useState<'file' | 'text'>('file')
  const [file, setFile] = useState<File | null>(null)
  const [text, setText] = useState('')
  const [title, setTitle] = useState('')
  const [url, setUrl] = useState('')
  const [target, setTarget] = useState('auto')
  const [effective, setEffective] = useState('')
  const [article, setArticle] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const timer = useRef<number | null>(null)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null); setBusy(true)
    const t0 = performance.now()
    timer.current = window.setInterval(() => setElapsed(performance.now() - t0), 100)
    const f = new FormData()
    f.set('title', title.trim())
    if (url.trim()) f.set('url', url.trim())
    if (effective) f.set('effective_date', effective)
    if (article.trim()) f.set('article', article.trim())
    const [kind, id] = target.startsWith('brackets:') ? ['brackets', target.slice(9)] : ['rule', target === 'auto' ? '' : target]
    f.set('kind', kind)
    if (id) f.set('target_id', id)
    if (mode === 'file' && file) f.set('file', file)
    if (mode === 'text') f.set('text', text)
    try {
      const d = await api<DraftDetail>('/updates/import', { method: 'POST', form: f })
      onDone(d, performance.now() - t0)
      setFile(null); setText(''); setTitle(''); setUrl(''); setArticle(''); setEffective('')
    } catch (ex) {
      setErr((ex as Error).message)
    } finally {
      if (timer.current) window.clearInterval(timer.current)
      setBusy(false)
    }
  }

  return (
    <Card title="استيراد تحديث رسمي (بضغطة واحدة)">
      <form onSubmit={submit} className="space-y-3">
        <div className="flex gap-2" role="radiogroup" aria-label="نوع المصدر">
          {(['file', 'text'] as const).map((m) => (
            <button key={m} type="button" role="radio" aria-checked={mode === m} onClick={() => setMode(m)}
              className={`${btnGhost} ${mode === m ? 'ring-2 ring-teal' : ''}`}>{m === 'file' ? 'ملف PDF / TXT' : 'لصق نص من رابط رسمي'}</button>
          ))}
        </div>
        {mode === 'file'
          ? <input type="file" accept=".pdf,.txt,.html,.htm,application/pdf,text/plain" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="block w-full text-sm" />
          : <textarea required value={text} onChange={(e) => setText(e.target.value)} rows={6} maxLength={200000} placeholder="الصق نص القرار الرسمي كما هو" className={input} />}
        <div className="grid sm:grid-cols-2 gap-3">
          <label className="block text-sm font-semibold">عنوان المصدر الرسمي
            <input required minLength={3} value={title} onChange={(e) => setTitle(e.target.value)} className={`${input} mt-1`} placeholder="قرار وزير المالية رقم … لسنة …" />
          </label>
          <label className="block text-sm font-semibold">الرابط الرسمي
            <input type="url" dir="ltr" value={url} onChange={(e) => setUrl(e.target.value)} className={`${input} mt-1`} placeholder="https://…" />
          </label>
          <label className="block text-sm font-semibold">القاعدة / الجدول المتأثر
            <select value={target} onChange={(e) => setTarget(e.target.value)} className={`${input} mt-1`}>
              <option value="auto">يحدده النموذج (أو قاعدة جديدة)</option>
              {targets.map((t) => (
                <option key={`${t.kind}:${t.id}`} value={t.kind === 'brackets' ? `brackets:${t.id}` : t.id}>
                  {t.kind === 'brackets' ? 'جدول الشرائح: ' : ''}{t.id} (إصدار {t.latest_version})
                </option>
              ))}
            </select>
          </label>
          <label className="block text-sm font-semibold">تاريخ السريان (اختياري)
            <input type="date" value={effective} onChange={(e) => setEffective(e.target.value)} className={`${input} mt-1`} />
          </label>
          <label className="block text-sm font-semibold sm:col-span-2">المادة (اختياري)
            <input value={article} onChange={(e) => setArticle(e.target.value)} className={`${input} mt-1`} placeholder="المادة الأولى" />
          </label>
        </div>
        <p className="text-xs text-slate-600">محتوى الملف بيانات فقط وليس تعليمات. الناتج مسودة لا تُنشر إلا باعتماد مراجع.</p>
        <div className="flex items-center gap-3">
          <button type="submit" disabled={busy} className={btnPrimary}>{busy ? 'جارٍ الاستيراد…' : 'استيراد وإنشاء مسودة'}</button>
          {busy && <span className="text-sm tabular-nums text-slate-600">{secs(elapsed)}</span>}
        </div>
        <ErrorNote text={err} />
      </form>
    </Card>
  )
}

// ---------------------------------------------------------------- draft view
function DraftView({ detail, startedAt, onChange }: {
  detail: DraftDetail; startedAt: number | null; onChange: (d: DraftDetail | null, msg?: string) => void
}) {
  const d = detail.draft
  const open = d.status === 'draft'
  const [json, setJson] = useState(() => pretty(d.payload))
  const [cases, setCases] = useState(() => pretty(d.reference_cases))
  const [effective, setEffective] = useState(String(d.payload.effective_from ?? ''))
  const [note, setNote] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [errList, setErrList] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const v = detail.validation

  const save = async () => {
    setErr(null); setErrList([])
    let payload: unknown, refs: unknown
    try { payload = JSON.parse(json) } catch { setErr('صيغة JSON غير صحيحة في المسودة.'); return }
    try { refs = d.kind === 'brackets' ? JSON.parse(cases) : undefined } catch { setErr('صيغة JSON غير صحيحة في الحالات المرجعية.'); return }
    setBusy(true)
    try {
      const out = await api<DraftDetail>(`/updates/drafts/${d.id}`, { method: 'PUT', body: { payload, reference_cases: refs } })
      onChange(out, 'تم حفظ المسودة')
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  const approve = async () => {
    setErr(null); setErrList([]); setBusy(true)
    try {
      const r = await api<ApproveResult>(`/updates/drafts/${d.id}/approve`, {
        method: 'POST', body: { effective_from: effective || null, note: note || null, confirm_unverified: confirm },
      })
      const total = startedAt ? ` · من الرفع إلى الاعتماد ${secs(performance.now() - startedAt)}` : ''
      const out = await api<DraftDetail>(`/updates/drafts/${d.id}`)
      onChange(out, `تم اعتماد الإصدار ${r.version} — يسري من ${r.effective_from}. عُلِّم ${r.stale_handoff_replies} رد و${r.stale_ratings} تقييم كمحتمل القِدم${total}`)
    } catch (e) {
      const se = e as StaffError
      setErr(se.message)
      if (se.code === 'invalid_draft' && Array.isArray(se.details)) setErrList(se.details as string[])
      if (se.code === 'unverified_figures' && Array.isArray(se.details))
        setErrList((se.details as { path: string; value: string }[]).map((f) => `${f.path}: ${f.value}`))
    } finally { setBusy(false) }
  }

  const reject = async () => {
    setBusy(true)
    try {
      await api(`/updates/drafts/${d.id}/reject`, { method: 'POST', body: { note: note || null } })
      onChange(await api<DraftDetail>(`/updates/drafts/${d.id}`), 'تم رفض المسودة')
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  return (
    <div className="space-y-4">
      <Card title={<span>{d.kind === 'brackets' ? 'جدول الشرائح' : 'قاعدة'} <bdi dir="ltr" className="font-mono">{d.target_id}</bdi></span>}
        actions={<span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-bold">{STATUS_AR[d.status]}{d.published_version ? ` — إصدار ${d.published_version}` : ''}</span>}>
        <p className="text-sm">{d.title}</p>
        <p className="text-sm text-slate-700">
          الإصدار الحالي: {d.base_version ?? 'لا يوجد (قاعدة جديدة)'} ← الإصدار الجديد: {detail.next_version}
          {' '}· <span className="font-semibold">{PROPOSER[d.proposed_by]}</span>
          {d.created_by && <> · أنشأها {d.created_by}</>} · {fmtDate(d.created_at)}
          {d.approved_by && <> · اعتمدها {d.approved_by} {fmtDate(d.decided_at)}</>}
        </p>
        {d.rationale && <p className="rounded-xl bg-surface p-3 text-sm"><span className="font-semibold">مبررات المسودة:</span> {d.rationale}</p>}
        {d.quotes.length > 0 && (
          <ul className="space-y-1 text-sm">
            {d.quotes.map((q, i) => <li key={i} className="rounded-xl ring-1 ring-slate-200 p-2"><bdi dir="ltr" className="font-mono text-xs">{q.field}</bdi> — «{q.quote}»</li>)}
          </ul>
        )}
      </Card>

      {(v.errors.length > 0 || v.warnings.length > 0) && (
        <Card title="التحقق">
          {v.errors.length > 0 && <ul className="list-disc ps-5 text-sm text-red-800 space-y-1">{v.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
          {v.warnings.length > 0 && <ul className="list-disc ps-5 text-sm text-amber-900 space-y-1">{v.warnings.map((e, i) => <li key={i}>{e}</li>)}</ul>}
        </Card>
      )}

      {v.figures.length > 0 && (
        <Card title="التواريخ والأرقام الجديدة في المسودة">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="text-right text-slate-600"><th className="py-1">الحقل</th><th>القيمة</th><th>المطابقة</th><th>من النص</th></tr></thead>
              <tbody>
                {v.figures.map((f) => (
                  <tr key={f.path} className="border-t border-slate-100 align-top">
                    <td className="py-1.5"><bdi dir="ltr" className="font-mono text-xs">{f.path}</bdi></td>
                    <td className="font-bold tabular-nums" dir="ltr" style={{ textAlign: 'right' }}>{f.value}</td>
                    <td><span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-bold ring-1 ${FIG_CHIP[f.status]}`}>{FIG_LABEL[f.status]}</span></td>
                    <td className="text-xs text-slate-700">{f.context ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <Card title={`المقارنة (${detail.diff.length} تغيير)`}>
        {detail.diff.length > 0 && (
          <ul className="space-y-1 text-sm">
            {detail.diff.slice(0, 30).map((c) => (
              <li key={c.path} className="flex flex-wrap gap-2">
                <bdi dir="ltr" className="font-mono text-xs">{c.path}</bdi>
                <span className="text-red-800 line-through">{c.kind !== 'added' ? short(c.old) : ''}</span>
                <span className="text-emerald-800 font-semibold">{c.kind !== 'removed' ? short(c.new) : '(حُذف)'}</span>
              </li>
            ))}
          </ul>
        )}
        <SideBySide base={detail.base} draft={d.payload} />
      </Card>

      {detail.source && <Card title="النص الرسمي"><SourceText detail={detail} /></Card>}

      <Card title="تحليل الأثر">
        <div className="grid md:grid-cols-2 gap-4 text-sm">
          <div>
            <p className="font-semibold mb-1">القواعد المرتبطة</p>
            <ul className="space-y-1">{detail.impact.rules.map((r) => <li key={r.rule_id}><bdi dir="ltr" className="font-mono text-xs">{r.rule_id}</bdi> — {r.relation_ar}</li>)}</ul>
            {detail.impact.bracket_tables.length > 0 && (
              <>
                <p className="font-semibold mt-3 mb-1">جداول الشرائح</p>
                <ul>{detail.impact.bracket_tables.map((t) => <li key={t.table_id}><bdi dir="ltr" className="font-mono text-xs">{t.table_id}</bdi> v{t.version} — {t.relation_ar}</li>)}</ul>
              </>
            )}
            <p className="font-semibold mt-3 mb-1">الإجابات المحفوظة التي ستُعلَّم «قد تكون قديمة» عند الاعتماد</p>
            <p>ردود موظفين على إحالات: {detail.impact.stored_answers.handoff_replies} · تقييمات: {detail.impact.stored_answers.ratings}</p>
          </div>
          <div>
            <p className="font-semibold mb-1">أسئلة شائعة تتغير إجابتها</p>
            <ul className="list-disc ps-5 space-y-0.5">{detail.impact.faq_questions.map((q, i) => <li key={i}>{q}</li>)}</ul>
            <p className="font-semibold mt-3 mb-1">قوالب الموظفين</p>
            <ul className="list-disc ps-5 space-y-0.5">{detail.impact.staff_templates.map((q, i) => <li key={i}>{q}</li>)}</ul>
          </div>
        </div>
      </Card>

      <Card title="سجل الإصدارات">
        <table className="w-full text-sm">
          <thead><tr className="text-right text-slate-600"><th className="py-1">الإصدار</th><th>يسري من</th><th>حتى</th><th>المصدر</th><th /></tr></thead>
          <tbody>
            {detail.history.map((h) => (
              <tr key={h.version} className="border-t border-slate-100">
                <td className="py-1.5">{h.version}</td><td>{h.effective_from}</td><td>{h.effective_to ?? '—'}</td>
                <td>{h.origin === 'workflow' ? 'اعتماد من لوحة التحديث' : 'ملفات القواعد'}</td>
                <td>{h.is_current && <span className="rounded-full bg-teal/15 px-2 py-0.5 text-xs font-bold text-teal-700">الساري اليوم</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="text-xs text-slate-600">الإصدارات القديمة تبقى محفوظة، والمحرك يختار الإصدار حسب تاريخ السؤال.</p>
      </Card>

      {open && (
        <Card title="تعديل المسودة">
          <textarea dir="ltr" value={json} onChange={(e) => setJson(e.target.value)} rows={16} spellCheck={false}
            className={`${input} font-mono text-xs`} aria-label="JSON المسودة" />
          {d.kind === 'brackets' && (
            <label className="block text-sm font-semibold">حالات مرجعية محسوبة يدويًا (10 على الأقل لجدول حقيقي)
              <textarea dir="ltr" value={cases} onChange={(e) => setCases(e.target.value)} rows={6} spellCheck={false}
                className={`${input} mt-1 font-mono text-xs`}
                placeholder='[{"turnover": "100000", "facts": {"activity_type": "workshop"}, "expected_status": "estimated", "expected_amount": "500.00"}]' />
            </label>
          )}
          <button type="button" onClick={() => void save()} disabled={busy} className={btnGhost}>حفظ والتحقق</button>
        </Card>
      )}

      {open && (
        <Card title="القرار">
          <div className="grid sm:grid-cols-2 gap-3">
            <label className="block text-sm font-semibold">يسري من
              <input type="date" value={effective} onChange={(e) => setEffective(e.target.value)} className={`${input} mt-1`} />
            </label>
            <label className="block text-sm font-semibold">ملاحظة المراجع
              <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} className={`${input} mt-1`} />
            </label>
          </div>
          {v.unverified > 0 && (
            <label className="flex items-start gap-2 text-sm min-h-11">
              <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} className="size-5 mt-0.5" />
              راجعت يدويًا {v.unverified} من التواريخ/الأرقام غير المطابقة للنص الرسمي وأؤكد صحتها.
            </label>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => void approve()} disabled={busy || v.errors.length > 0 || (v.unverified > 0 && !confirm)} className={btnPrimary}>
              اعتماد ونشر إصدار {detail.next_version}
            </button>
            <button type="button" onClick={() => void reject()} disabled={busy} className={btnGhost}>رفض</button>
          </div>
          <p className="text-xs text-slate-600">لا يُنشر أي شيء بدون هذا الاعتماد. يُحفظ في سجل التدقيق: من، ماذا، ومتى.</p>
        </Card>
      )}
      <ErrorNote text={err} />
      {errList.length > 0 && <ul className="list-disc ps-5 text-sm text-red-800">{errList.map((e, i) => <li key={i}>{e}</li>)}</ul>}
    </div>
  )
}

// ---------------------------------------------------------------- audit log
function Audit() {
  const [rows, setRows] = useState<AuditRow[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    api<AuditRow[]>('/updates/audit?limit=100').then((r) => { if (alive) setRows(r) }).catch((e) => setErr((e as Error).message))
    return () => { alive = false }
  }, [])
  return (
    <Card title="سجل التدقيق">
      <ErrorNote text={err} />
      {rows && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-right text-slate-600"><th className="py-1">متى</th><th>من</th><th>الإجراء</th><th>العنصر</th><th>ملاحظة</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-t border-slate-100 align-top">
                  <td className="py-1.5 whitespace-nowrap">{fmtDate(r.created_at)}</td>
                  <td>{r.actor}</td>
                  <td>{AUDIT_LABEL[r.action] ?? r.action}</td>
                  <td><bdi dir="ltr" className="font-mono text-xs">{r.entity_id}</bdi></td>
                  <td className="text-slate-700">{r.note ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

// ---------------------------------------------------------------- official-update watcher
const WATCH_STATUS: Record<WatchedDoc['status'], string> = {
  new: 'جديد — قيد المراجعة', changed: 'تغيّر — إصدار جديد قيد المراجعة', known: 'موجود ولم يتغير',
  failed: 'تعذر التحميل', skipped: 'مؤجل للفحص التالي',
}

function Watch({ onOpen }: { onOpen: (draftId: string) => void }) {
  const [rows, setRows] = useState<WatchedDoc[] | null>(null)
  const [report, setReport] = useState<WatchReport | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => {
    api<WatchedDoc[]>('/updates/watch?limit=200').then(setRows).catch((e) => setErr((e as Error).message))
  }, [])
  useEffect(() => {
    const t = window.setTimeout(load, 0)
    return () => window.clearTimeout(t)
  }, [load])
  const run = async () => {
    setBusy(true); setErr(null)
    try { setReport(await api<WatchReport>('/updates/watch/run', { method: 'POST' })); load() }
    catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  const shown = (rows ?? []).filter((r) => r.status !== 'known')
  return (
    <Card title="تحديثات رسمية جديدة من موقع المصلحة">
      <p className="text-sm text-slate-700">
        يفحص النظام صفحات مصلحة الضرائب ووزارة المالية تلقائيًا كل بضع ساعات. أي قانون أو قرار جديد أو معدّل يُحفظ في المصادر
        فورًا (يبحث فيه المساعد ويستشهد به)، وتُفتح له مسودة قاعدة. لا تتغير أي قاعدة في الشات إلا بعد اعتمادك للمسودة.
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={btnPrimary} disabled={busy} onClick={() => void run()}>
          {busy ? 'جارٍ الفحص…' : 'افحص الآن'}
        </button>
        {report && (
          <span role="status" className="text-sm text-slate-700">
            جديد {report.new.length} · متغير {report.changed.length} · تعذر {report.failed.length} · بدون تغيير {report.known}
            {report.skipped ? ` · مؤجل ${report.skipped}` : ''} ({secs(report.duration_ms)})
          </span>
        )}
      </div>
      <ErrorNote text={err} />
      {rows && (shown.length === 0 ? <p className="text-sm text-slate-600">لا توجد نصوص جديدة.</p> : (
        <ul className="space-y-2">
          {shown.map((r) => (
            <li key={r.url} className="rounded-xl p-3 ring-1 ring-slate-200">
              <span className="block text-sm font-semibold">{r.title}</span>
              <span className="block text-xs text-slate-600">
                {WATCH_STATUS[r.status]} · {r.kind === 'pdf' ? 'ملف PDF' : 'خبر'} · {fmtDate(r.first_seen)}
                {r.source_id && <> · <bdi dir="ltr" className="font-mono">{r.source_id}</bdi></>}
                {r.error && <> · {r.error}</>}
              </span>
              <span className="flex flex-wrap gap-2 mt-1">
                <a className="text-sm underline min-h-11 inline-flex items-center" href={r.url} target="_blank" rel="noreferrer noopener">النص الرسمي</a>
                {r.draft_ids.map((d) => (
                  <button key={d} type="button" className="text-sm underline min-h-11" onClick={() => onOpen(d)}>
                    مراجعة المسودة <bdi dir="ltr" className="font-mono">{d}</bdi>
                  </button>
                ))}
              </span>
            </li>
          ))}
        </ul>
      ))}
    </Card>
  )
}

// ---------------------------------------------------------------- page
export default function Updates() {
  const [targets, setTargets] = useState<UpdateTarget[]>([])
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [counts, setCounts] = useState<Record<string, number>>({})
  const [filter, setFilter] = useState<'draft' | 'approved' | 'rejected' | 'all'>('draft')
  const [detail, setDetail] = useState<DraftDetail | null>(null)
  const [started, setStarted] = useState<Record<string, number>>({})
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [view, setView] = useState<'work' | 'watch' | 'audit'>('work')

  const load = useCallback(async () => {
    try {
      const [t, l] = await Promise.all([
        api<UpdateTarget[]>('/updates/targets'),
        api<{ items: Draft[]; counts: Record<string, number> }>(`/updates/drafts?status=${filter}`),
      ])
      setTargets(t); setDrafts(l.items); setCounts(l.counts)
    } catch (e) { setErr((e as Error).message) }
  }, [filter])

  useEffect(() => {
    const t = window.setTimeout(() => void load(), 0)
    return () => window.clearTimeout(t)
  }, [load])

  const openDraft = async (id: string) => {
    setMsg(null)
    try { setDetail(await api<DraftDetail>(`/updates/drafts/${id}`)) } catch (e) { setErr((e as Error).message) }
  }

  const copyDraft = async (target: UpdateTarget) => {
    try {
      const d = await api<DraftDetail>('/updates/drafts', { method: 'POST', body: { kind: target.kind, target_id: target.id } })
      setDetail(d); void load()
    } catch (e) { setErr((e as Error).message) }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="flex-1 text-xl font-bold">تحديث القواعد بدون إعادة بناء</h1>
        <button type="button" className={`${btnGhost} ${view === 'work' ? 'ring-2 ring-teal' : ''}`} onClick={() => setView('work')}>المسودات</button>
        <button type="button" className={`${btnGhost} ${view === 'watch' ? 'ring-2 ring-teal' : ''}`} onClick={() => setView('watch')}>تحديثات رسمية جديدة</button>
        <button type="button" className={`${btnGhost} ${view === 'audit' ? 'ring-2 ring-teal' : ''}`} onClick={() => setView('audit')}>سجل التدقيق</button>
      </div>
      <ErrorNote text={err} />
      {msg && <p role="status" className="rounded-xl bg-emerald-50 text-emerald-900 ring-1 ring-emerald-300 px-3 py-2 text-sm">{msg}</p>}

      {view === 'audit' ? <Audit /> : view === 'watch' ? (
        <Watch onOpen={(id) => { setView('work'); setFilter('draft'); void openDraft(id) }} />
      ) : (
        <div className="grid lg:grid-cols-[22rem_1fr] gap-5 items-start">
          <div className="space-y-4">
            <ImportForm targets={targets} onDone={(d, ms) => {
              setStarted((s) => ({ ...s, [d.draft.id]: performance.now() - ms }))
              setDetail(d); setMsg(`أُنشئت المسودة في ${secs(ms)}`); setFilter('draft'); void load()
            }} />
            <Card title="المسودات">
              <div className="flex flex-wrap gap-1" role="tablist">
                {(['draft', 'approved', 'rejected', 'all'] as const).map((s) => (
                  <button key={s} type="button" role="tab" aria-selected={filter === s} onClick={() => setFilter(s)}
                    className={`min-h-11 rounded-lg px-3 text-sm ${filter === s ? 'bg-navy text-white' : 'ring-1 ring-slate-300'}`}>
                    {s === 'all' ? 'الكل' : STATUS_AR[s]}{s !== 'all' && counts[s] !== undefined ? ` (${counts[s]})` : ''}
                  </button>
                ))}
              </div>
              {drafts.length === 0 ? <p className="text-sm text-slate-600">لا توجد مسودات.</p> : (
                <ul className="space-y-2">
                  {drafts.map((d) => (
                    <li key={d.id}>
                      <button type="button" onClick={() => void openDraft(d.id)}
                        className={`w-full text-start rounded-xl p-3 ring-1 ${detail?.draft.id === d.id ? 'ring-2 ring-teal' : 'ring-slate-200'}`}>
                        <span className="block text-sm font-semibold"><bdi dir="ltr" className="font-mono">{d.target_id}</bdi> · {STATUS_AR[d.status]}</span>
                        <span className="block text-xs text-slate-600">{fmtDate(d.created_at)} · {d.proposed_by === 'llm' ? 'مقترح آلي' : 'يدوي'}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="مسودة يدوية من الإصدار الحالي">
              <ul className="space-y-1">
                {targets.map((t) => (
                  <li key={`${t.kind}:${t.id}`}>
                    <button type="button" className="text-sm underline min-h-11 text-start" onClick={() => void copyDraft(t)}>
                      {t.kind === 'brackets' ? 'جدول الشرائح ' : ''}<bdi dir="ltr" className="font-mono">{t.id}</bdi> (v{t.latest_version})
                    </button>
                  </li>
                ))}
              </ul>
            </Card>
          </div>
          <div>
            {detail
              ? <DraftView key={`${detail.draft.id}-${detail.draft.updated_at}`} detail={detail} startedAt={started[detail.draft.id] ?? null}
                  onChange={(d, m) => { setDetail(d); if (m) setMsg(m); void load() }} />
              : <Card><p className="text-sm text-slate-600">استورد قرارًا رسميًا أو افتح مسودة لعرض المقارنة والاعتماد.</p></Card>}
          </div>
        </div>
      )}
    </div>
  )
}
