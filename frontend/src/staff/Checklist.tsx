import { useEffect, useMemo, useState } from 'react'
import { api, OVERALL_LABEL, type Evaluation, type FactOut, type ReplyOut, type Result, type RuleInfo } from './api'
import { btnGhost, btnPrimary, Card, CopyButton, ErrorNote, input, Rate, ResultChip } from './ui'

type Facts = Record<string, string | boolean>

function FactPicker({ fact, value, onChange }: { fact: FactOut; value: string | boolean | undefined; onChange: (v: string | boolean | undefined) => void }) {
  const name = `fact-${fact.id}`
  const opts = [...fact.options, { value: '__unknown__', label: 'غير معروف' }]
  return (
    <fieldset className="space-y-1">
      <legend className="text-sm font-semibold">{fact.label}</legend>
      <div className="flex flex-wrap gap-2">
        {opts.map((o) => {
          const checked = o.value === '__unknown__' ? value === undefined : value === o.value
          return (
            <label key={String(o.value)}
              className={`min-h-11 inline-flex items-center gap-2 rounded-xl px-3 text-sm ring-1 cursor-pointer ${checked ? 'bg-navy text-white ring-navy' : 'bg-white ring-slate-300 hover:bg-slate-50'}`}>
              <input type="radio" name={name} className="sr-only" checked={checked}
                onChange={() => onChange(o.value === '__unknown__' ? undefined : o.value)} />
              {o.label}
            </label>
          )
        })}
      </div>
    </fieldset>
  )
}

/** Pick a rule, set the facts, watch the deterministic engine result update; then build a cited reply. */
export function Checklist() {
  const [rules, setRules] = useState<RuleInfo[]>([])
  const [ruleId, setRuleId] = useState('')
  const [facts, setFacts] = useState<Facts>({})
  const [ev, setEv] = useState<Evaluation | null>(null)
  const [lang, setLang] = useState<'ar' | 'en'>('ar')
  const [reply, setReply] = useState<ReplyOut | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    void api<RuleInfo[]>('/rules').then((r) => { setRules(r); if (r[0]) setRuleId(r[0].rule_id) })
      .catch((e) => setErr((e as Error).message))
  }, [])

  const rule = useMemo(() => rules.find((r) => r.rule_id === ruleId) ?? null, [rules, ruleId])
  const factById = useMemo(() => new Map(rule?.facts.map((f) => [f.id, f]) ?? []), [rule])

  useEffect(() => {
    if (!ruleId) return
    let alive = true
    const t = window.setTimeout(() => {
      void api<Evaluation>('/rules/evaluate', { method: 'POST', body: { rule_id: ruleId, facts } })
        .then((r) => { if (alive) { setEv(r); setErr(null) } })
        .catch((e) => { if (alive) setErr((e as Error).message) })
    }, 150)
    return () => { alive = false; window.clearTimeout(t) }
  }, [ruleId, facts])

  const results = new Map<string, Result>(ev?.conditions.map((c) => [c.id, c.result]) ?? [])

  const generate = async () => {
    setBusy(true); setErr(null)
    try {
      const r = await api<ReplyOut>('/reply-template', { method: 'POST', body: { rule_id: ruleId, facts, lang } })
      setReply(r); setText(r.text)
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <div className="space-y-4">
        <Card title="فحص الحالة">
          <label className="block text-sm font-semibold">القاعدة
            <select value={ruleId} onChange={(e) => { setRuleId(e.target.value); setFacts({}); setReply(null) }}
              className={`${input} mt-1`} data-testid="checklist-rule">
              {rules.map((r) => <option key={r.rule_id} value={r.rule_id}>{r.title}{r.is_sample ? ' (تجريبية)' : ''}</option>)}
            </select>
          </label>
          {rule?.is_sample && <p className="text-xs text-amber-800">قاعدة تجريبية بقيم وهمية للاختبار، ليست نصًا قانونيًا.</p>}
          <ol className="space-y-3">
            {rule?.conditions.map((c) => (
              <li key={c.id} className="rounded-xl ring-1 ring-slate-200 p-3 space-y-2" data-testid={`cond-${c.id}`}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-semibold text-sm">{c.is_exclusion ? 'استثناء: ' : ''}{c.label}</p>
                  {results.get(c.id) && <ResultChip result={results.get(c.id)!} />}
                </div>
                {c.facts.map((fid) => {
                  const f = factById.get(fid)
                  return f ? (
                    <FactPicker key={fid} fact={f} value={facts[fid]}
                      onChange={(v) => { setReply(null); setFacts((prev) => {
                        const next = { ...prev }
                        if (v === undefined) delete next[fid]; else next[fid] = v
                        return next
                      }) }} />
                  ) : null
                })}
                {c.needs_review && <p className="text-xs text-amber-800">نص هذا الشرط غير قاطع: يحتاج تقدير موظف.</p>}
              </li>
            ))}
          </ol>
        </Card>
      </div>
      <div className="space-y-4">
        <Card title="نتيجة المحرك">
          {ev ? (
            <div className="space-y-2" aria-live="polite" data-testid="checklist-result">
              <p className="text-lg font-bold">{OVERALL_LABEL[ev.status]}</p>
              {ev.missing_facts.length > 0 && (
                <p className="text-sm">ينقص: {ev.missing_facts.map((f) => factById.get(f)?.label ?? f).join('، ')}</p>
              )}
              {ev.deadline.date && (
                <p className={`text-sm font-semibold ${ev.deadline.expired || ev.expired ? 'text-red-800' : ''}`}>
                  الموعد النهائي: {ev.deadline.date} — {ev.deadline.expired || ev.expired ? 'انتهت المهلة' : `متبقٍ ${ev.deadline.days_left} يومًا`}
                </p>
              )}
              {ev.alternatives.length > 0 && <p className="text-sm">البدائل: {ev.alternatives.map((a) => a.title_ar).join('، ')}</p>}
              <p className="text-xs text-slate-600">المصدر: {ev.citation.title} — {ev.citation.article} (سريان {ev.citation.effective_date})</p>
              <p className="text-xs text-slate-600">نتيجة استرشادية من محرك القواعد، وليست قرارًا قانونيًا.</p>
            </div>
          ) : <p className="text-sm text-slate-600">…</p>}
        </Card>
        <Card title="قالب الرد">
          <div className="flex flex-wrap items-end gap-2">
            <label className="text-sm font-semibold">لغة الرد
              <select value={lang} onChange={(e) => setLang(e.target.value as 'ar' | 'en')} className={`${input} mt-1 w-auto`}>
                <option value="ar">العربية</option><option value="en">English</option>
              </select>
            </label>
            <button type="button" className={btnPrimary} disabled={!ruleId || busy} onClick={() => void generate()}
              data-testid="reply-generate">{busy ? 'جارٍ الإنشاء…' : 'إنشاء رد موثق'}</button>
          </div>
          {reply && (
            <div className="space-y-2">
              {reply.degraded && <p className="text-xs text-slate-600">وضع مبسط: الرد مبني من محرك القواعد دون صياغة آلية.</p>}
              <label className="block text-sm font-semibold">النص (يمكنك تعديله)
                <textarea dir="auto" value={text} onChange={(e) => setText(e.target.value)} rows={14}
                  className={`${input} mt-1 leading-relaxed`} data-testid="reply-text" />
              </label>
              <div className="flex flex-wrap gap-2">
                <CopyButton text={text} />
                <button type="button" className={btnGhost} onClick={() => setText(reply.text)}>استعادة النص الأصلي</button>
              </div>
              <Rate kind="template" answerText={reply.text} ruleIds={[reply.rule_id]} />
            </div>
          )}
          <ErrorNote text={err} />
        </Card>
      </div>
    </div>
  )
}
