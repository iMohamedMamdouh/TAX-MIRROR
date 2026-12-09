import { useCallback, useEffect, useState } from 'react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import {
  api, CHANNEL_LABEL, LABEL_SOURCE, LANGUAGE_LABEL, roleAtLeast,
  type Dashboard as Data, type FrictionPoint, type Ops, type QuestionGroup, type Role, type Split,
} from './api'
import { btnGhost, Card, ErrorNote } from './ui'

// Status colours: answered / clarify / handoff / out of scope. Same order everywhere.
const C = { answered: '#0f766e', clarify: '#d4a017', handoff: '#16325c', oos: '#94a3b8', bar: '#14b8a6' }
const nf = new Intl.NumberFormat('ar-EG-u-nu-latn')
const fmt = (n: number) => nf.format(n)
const DAY_OPTIONS = [7, 30, 90]

function SyntheticBadge() {
  return <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-900 ring-1 ring-amber-300">بيانات تجريبية</span>
}

function Kpi({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-2xl bg-white ring-1 ring-slate-200 shadow-sm p-4">
      <p className="text-sm text-slate-600">{label}</p>
      <p className="mt-1 text-2xl font-bold tabular-nums" dir="ltr" style={{ textAlign: 'right' }}>{value}</p>
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </div>
  )
}

function SplitBars({ split, labels, minGroup }: { split: Split; labels: Record<string, string>; minGroup: number }) {
  const total = split.buckets.reduce((s, b) => s + b.count, 0) + split.hidden
  const rows = split.buckets.map((b) => ({ name: labels[b.key] ?? b.key, count: b.count }))
  if (split.hidden) rows.push({ name: `مجموعات أقل من ${minGroup}`, count: split.hidden })
  if (!total) return <p className="text-sm text-slate-600">لا توجد بيانات كافية.</p>
  return (
    <ul className="space-y-2">
      {rows.map((r) => (
        <li key={r.name}>
          <div className="flex justify-between text-sm"><span>{r.name}</span><span className="tabular-nums">{fmt(r.count)} · {Math.round((r.count / total) * 100)}%</span></div>
          <div className="mt-1 h-2.5 rounded-full bg-slate-100" aria-hidden>
            <div className="h-2.5 rounded-full" style={{ width: `${(r.count / total) * 100}%`, background: r.name.startsWith('مجموعات') ? C.oos : C.bar }} />
          </div>
        </li>
      ))}
    </ul>
  )
}

function Groups({ items, empty, minGroup }: { items: QuestionGroup[]; empty: string; minGroup: number }) {
  if (!items.length) return <p className="text-sm text-slate-600">{empty} (لا تظهر أي مجموعة أقل من {minGroup} أسئلة.)</p>
  const max = Math.max(...items.map((g) => g.count))
  return (
    <ol className="space-y-3">
      {items.map((g, i) => (
        <li key={`${g.label}-${i}`} className="space-y-1">
          <div className="flex flex-wrap items-start gap-2">
            <span className="mt-0.5 inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-navy text-xs font-bold text-white">{i + 1}</span>
            <p className="flex-1 font-semibold">{g.label}</p>
            {g.synthetic && <SyntheticBadge />}
            <span className="text-sm tabular-nums text-slate-700">{fmt(g.count)} · {g.share_pct}%</span>
          </div>
          <div className="ms-8 h-2 rounded-full bg-slate-100" aria-hidden>
            <div className="h-2 rounded-full bg-teal-700" style={{ width: `${(g.count / max) * 100}%` }} />
          </div>
          <p className="ms-8 text-xs text-slate-500">
            {LABEL_SOURCE[g.label_source]}{g.topics.length && g.label_source !== 'topic' ? ` · ${g.topics.join('، ')}` : ''}
          </p>
        </li>
      ))}
    </ol>
  )
}

function Friction({ items, minGroup }: { items: FrictionPoint[]; minGroup: number }) {
  if (!items.length) return <p className="text-sm text-slate-600">لا توجد نقاط احتكاك بعد (الحد الأدنى {minGroup} حالات).</p>
  const data = items.map((f) => ({ name: f.condition_label, unknown: f.unknown, not_met: f.not_met, needs_review: f.needs_review }))
  return (
    <div className="space-y-4">
      <div style={{ height: Math.max(180, items.length * 44) }} dir="ltr">
        <ResponsiveContainer>
          <BarChart data={data} layout="vertical" margin={{ left: 8, right: 8 }}>
            <CartesianGrid strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" allowDecimals={false} reversed />
            <YAxis type="category" dataKey="name" width={220} orientation="right" tick={{ fontSize: 12 }}
              tickFormatter={(v: string) => (v.length > 34 ? `${v.slice(0, 33)}…` : v)} />
            <Tooltip />
            <Legend />
            <Bar dataKey="unknown" name="غير معروف" stackId="f" fill={C.clarify} />
            <Bar dataKey="not_met" name="غير مستوفى" stackId="f" fill="#b91c1c" />
            <Bar dataKey="needs_review" name="يحتاج مراجعة" stackId="f" fill={C.handoff} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <table className="w-full text-sm">
        <thead><tr className="text-right text-slate-600"><th className="py-1">الشرط</th><th>القاعدة</th><th>تم تقييمه</th><th>نسبة الاحتكاك</th></tr></thead>
        <tbody>
          {items.map((f) => (
            <tr key={`${f.rule_id}-${f.condition_id}`} className="border-t border-slate-100 align-top">
              <td className="py-1.5">{f.condition_label} {f.synthetic && <SyntheticBadge />}</td>
              <td className="text-slate-700">{f.rule_title}</td>
              <td className="tabular-nums">{fmt(f.evaluated)}</td>
              <td className="tabular-nums font-semibold">{f.friction_pct}%</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function OpsPanel({ ops }: { ops: Ops }) {
  const cost = ops.cost_per_1000_questions_usd
  return (
    <Card title={<span className="flex items-center gap-2">لوحة التشغيل والتكلفة {ops.synthetic_events > 0 && <SyntheticBadge />}</span>}>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Kpi label="طلبات في اليوم (متوسط)" value={fmt(Math.round(ops.requests / Math.max(1, ops.window_days)))} hint={`الإجمالي ${fmt(ops.requests)}`} />
        <Kpi label="متوسط الرموز لكل إجابة" value={fmt(Math.round(ops.avg_tokens_per_answer))} />
        <Kpi label="التكلفة التقديرية لكل 1000 سؤال" value={cost === null ? '—' : `$${cost.toFixed(2)}`}
          hint={cost === null ? `أضف أسعار ${ops.unpriced_models.join('، ') || 'النماذج'} في LLM_PRICES` : 'من الأسعار المضبوطة في LLM_PRICES'} />
        <Kpi label="نسبة الوضع البديل (بدون نموذج)" value={`${ops.degraded_pct}%`} hint={`أخطاء النموذج ${ops.llm_error_pct}% · رجوع للقالب ${ops.validator_fallback_pct}%`} />
        <Kpi label="زمن الاستجابة p95" value={`${fmt(ops.p95_latency_ms)} ms`} hint={`المتوسط ${fmt(ops.avg_latency_ms)} ms`} />
        <Kpi label="استخدام أداة التقدير" value={fmt(ops.estimator_uses)} hint="عدد المرات فقط — بدون مبالغ" />
      </div>
      <div className="h-56" dir="ltr">
        <ResponsiveContainer>
          <BarChart data={ops.requests_per_day}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} />
            <XAxis dataKey="key" tick={{ fontSize: 11 }} tickFormatter={(d: string) => d.slice(5)} reversed />
            <YAxis allowDecimals={false} orientation="right" />
            <Tooltip formatter={(v) => [v, 'طلبات']} />
            <Bar dataKey="count" name="طلبات" fill={C.bar} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      {ops.models.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-right text-slate-600"><th className="py-1">النموذج</th><th>الاستدعاءات</th><th>فشل</th><th>رموز الإدخال</th><th>رموز الإخراج</th><th>التكلفة</th></tr></thead>
            <tbody>
              {ops.models.map((m) => (
                <tr key={m.model} className="border-t border-slate-100 tabular-nums">
                  <td className="py-1.5" dir="ltr" style={{ textAlign: 'right' }}>{m.model}</td>
                  <td>{fmt(m.calls)}</td><td>{fmt(m.failed_calls)}</td><td>{fmt(m.input_tokens)}</td><td>{fmt(m.output_tokens)}</td>
                  <td>{m.cost_usd === null ? 'غير مسعّر' : `$${m.cost_usd.toFixed(4)}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

export default function Dashboard({ role }: { role: Role }) {
  const [days, setDays] = useState(30)
  const [synthetic, setSynthetic] = useState(true)
  const [data, setData] = useState<Data | null>(null)
  const [ops, setOps] = useState<Ops | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const isAdmin = roleAtLeast(role, 'admin')

  const load = useCallback(async () => {
    setBusy(true); setErr(null)
    try {
      const q = `?days=${days}&include_synthetic=${synthetic}`
      const [d, o] = await Promise.all([
        api<Data>(`/dashboard${q}&lang=ar`),
        isAdmin ? api<Ops>(`/ops${q}`) : Promise.resolve(null),
      ])
      setData(d); setOps(o)
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }, [days, synthetic, isAdmin])

  useEffect(() => {
    const t = window.setTimeout(() => void load(), 0)
    return () => window.clearTimeout(t)
  }, [load])

  const k = data?.kpis
  const trend = data?.trend.map((r) => ({ ...r, day: r.day.slice(5) })) ?? []

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="flex-1 text-xl font-bold">رادار الغموض — لوحة المؤشرات</h1>
        <label className="flex items-center gap-2 text-sm">الفترة
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="min-h-11 rounded-xl border border-slate-300 bg-white px-3">
            {DAY_OPTIONS.map((d) => <option key={d} value={d}>آخر {d} يومًا</option>)}
          </select>
        </label>
        <label className="flex min-h-11 items-center gap-2 text-sm">
          <input type="checkbox" checked={synthetic} onChange={(e) => setSynthetic(e.target.checked)} className="size-5" />
          تضمين البيانات التجريبية
        </label>
        <button type="button" onClick={() => void load()} disabled={busy} className={btnGhost}>{busy ? 'جارٍ التحميل…' : 'تحديث'}</button>
      </div>
      <ErrorNote text={err} />

      {data && (
        <>
          <p className="rounded-xl bg-slate-50 ring-1 ring-slate-200 px-3 py-2 text-sm text-slate-700">
            كل الأرقام مجمعة ومجهولة المصدر. لا يُعرض نص أي سؤال، ولا تظهر أي مجموعة أقل من {data.min_group} أسئلة.
            {data.synthetic_events > 0 && <> <SyntheticBadge /> {fmt(data.synthetic_events)} حدثًا تجريبيًا من سكربت التعبئة، و{fmt(data.real_events)} حدثًا حقيقيًا.</>}
          </p>

          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-7 gap-3">
            <Kpi label="إجمالي الأسئلة" value={fmt(k!.total_questions)} />
            <Kpi label="أُجيب بدون موظف" value={`${k!.answered_pct}%`} />
            <Kpi label="طلب توضيح" value={`${k!.clarify_pct}%`} />
            <Kpi label="تحويل لموظف" value={`${k!.handoff_pct}%`} />
            <Kpi label="خارج النطاق" value={`${k!.out_of_scope_pct}%`} />
            <Kpi label="متوسط زمن الاستجابة" value={`${fmt(k!.avg_latency_ms)} ms`} />
            <Kpi label="استخدام أداة التقدير" value={fmt(k!.estimator_uses)} hint="بدون مبالغ" />
          </div>

          <Card title="الاتجاه اليومي">
            <div className="h-64" dir="ltr">
              <ResponsiveContainer>
                <AreaChart data={trend}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="day" tick={{ fontSize: 11 }} reversed />
                  <YAxis allowDecimals={false} orientation="right" />
                  <Tooltip />
                  <Legend />
                  <Area type="monotone" dataKey="answered" name="أُجيب" stackId="s" stroke={C.answered} fill={C.answered} fillOpacity={0.7} />
                  <Area type="monotone" dataKey="clarify" name="توضيح" stackId="s" stroke={C.clarify} fill={C.clarify} fillOpacity={0.7} />
                  <Area type="monotone" dataKey="handoff" name="تحويل" stackId="s" stroke={C.handoff} fill={C.handoff} fillOpacity={0.7} />
                  <Area type="monotone" dataKey="out_of_scope" name="خارج النطاق" stackId="s" stroke={C.oos} fill={C.oos} fillOpacity={0.7} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
            <p className="text-xs text-slate-500">الأيام التي بها أقل من {data.min_group} أسئلة تظهر بدون تفصيل.</p>
          </Card>

          <div className="grid md:grid-cols-2 gap-5">
            <Card title="اللغة"><SplitBars split={data.languages} labels={LANGUAGE_LABEL} minGroup={data.min_group} /></Card>
            <Card title="قناة الإدخال"><SplitBars split={data.channels} labels={CHANNEL_LABEL} minGroup={data.min_group} /></Card>
          </div>

          <div className="grid lg:grid-cols-2 gap-5">
            <Card title="أكثر 10 أسئلة تكرارًا">
              <Groups items={data.top_questions} empty="لا توجد مجموعات كافية" minGroup={data.min_group} />
            </Card>
            <Card title="موضوعات غير مغطاة (تحتاج محتوى)">
              <Groups items={data.uncovered} empty="لا توجد موضوعات غير مغطاة" minGroup={data.min_group} />
            </Card>
          </div>

          <Card title="رادار الغموض التشريعي — الشروط الأكثر احتكاكًا">
            <p className="text-sm text-slate-600">الشروط التي تكون نتيجتها غالبًا «غير معروف» أو «غير مستوفى»: مرشحة لتوضيح النص أو تبسيط السؤال.</p>
            <Friction items={data.friction} minGroup={data.min_group} />
          </Card>
        </>
      )}

      {ops && <OpsPanel ops={ops} />}
    </div>
  )
}
