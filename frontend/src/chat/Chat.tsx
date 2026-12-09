import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, ask, estimate, readHandoff, requestHandoff, sendDocument, sendVoice, type HandoffInfo } from '../api/client'
import type { Answer, InputSource } from '../api/types'
import { strings, type Lang, type Strings } from '../i18n/strings'
import { forgetHandoff, savedHandoffs, type SavedHandoff } from '../lib/handoffs'
import { navigate } from '../lib/router'
import { AnswerCard } from './AnswerCard'
import { ConfirmCard } from './ConfirmCard'
import { EstimatorCard } from './EstimatorCard'
import { HandoffStatus } from './HandoffStatus'
import { ShieldIcon, UserIcon } from './Icons'
import { InputBar } from './InputBar'

type Origin = 'ask' | 'estimate' | 'intake'
type Item =
  | { id: number; kind: 'user'; text: string; source: InputSource | 'estimate'; fromOption?: boolean }
  | { id: number; kind: 'handoff'; handoffId: string; sid: string; info: HandoffInfo }
  | { id: number; kind: 'answer'; answer: Answer; origin: Origin }
  | { id: number; kind: 'pending'; label: string }
  | { id: number; kind: 'error'; message: string; retry?: () => void }

let nextId = 1

function errorMessage(e: unknown, s: Strings, lang: Lang): string {
  if (e instanceof ApiError) {
    if (e.code === 'network') return s.errorNetwork
    if (e.status === 429) return e.messages[lang] ?? s.errorRateLimited
    return e.messages[lang] ?? s.errorGeneric
  }
  return s.errorGeneric
}

function Welcome({ s, onStarter, disabled }: { s: Strings; onStarter: (q: string) => void; disabled: boolean }) {
  const link = (to: string, label: string) => (
    <a href={to} onClick={(e) => { e.preventDefault(); navigate(to) }}
      className="font-semibold text-teal-800 underline underline-offset-4">{label}</a>
  )
  return (
    <section className="rounded-2xl bg-white shadow-sm ring-1 ring-slate-200 p-5 space-y-3">
      <div className="flex items-center gap-3">
        <img src="/logo.svg" alt="" width="56" height="56" className="size-14 shrink-0" />
        <h2 className="text-xl font-bold">{s.welcomeTitle}</h2>
      </div>
      <p className="leading-relaxed">{s.welcomeBody}</p>
      <p className="flex items-start gap-2 rounded-xl bg-teal/10 text-teal-800 px-3 py-2 text-sm">
        <ShieldIcon className="size-5 shrink-0 mt-0.5" /><span>{s.noPii}</span>
      </p>
      <p className="text-sm text-slate-600">
        {s.notOfficial} {link('/privacy', s.readPrivacy)} · {link('/terms', s.readTerms)}
      </p>
      <EarlierRequests s={s} />
      <div className="flex flex-wrap gap-2 pt-1">
        {s.starters.map((q) => (
          <button key={q} type="button" disabled={disabled} onClick={() => onStarter(q)}
            className="min-h-11 rounded-full bg-surface ring-1 ring-slate-200 px-4 py-2 text-sm font-semibold hover:ring-teal text-start">
            {q}
          </button>
        ))}
      </div>
    </section>
  )
}

/** Staff replies to requests made earlier from this browser (request number + random conversation id only). */
function EarlierRequests({ s }: { s: Strings }) {
  const [items, setItems] = useState<{ saved: SavedHandoff; info: HandoffInfo }[]>([])
  useEffect(() => {
    let alive = true
    void Promise.all(savedHandoffs().map(async (saved) => {
      try {
        return { saved, info: await readHandoff(saved.id, saved.sid) }
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) forgetHandoff(saved.id)
        return null
      }
    })).then((rows) => { if (alive) setItems(rows.filter((r) => r !== null)) })
    return () => { alive = false }
  }, [])
  if (items.length === 0) return null
  const lang: Lang = s === strings.en ? 'en' : 'ar'
  return (
    <div className="space-y-2" data-testid="earlier-requests">
      <h3 className="font-bold text-sm">{s.handoffMine}</h3>
      {items.map(({ saved, info }) => (
        <div key={saved.id} className="space-y-1">
          <HandoffStatus id={saved.id} sessionId={saved.sid} uiLang={lang} initial={info} />
          <button type="button" onClick={() => { forgetHandoff(saved.id); setItems((l) => l.filter((x) => x.saved.id !== saved.id)) }}
            className="min-h-11 px-2 text-xs text-slate-600 underline underline-offset-4">{s.handoffDismiss}</button>
        </div>
      ))}
    </div>
  )
}

export function Chat({ uiLang }: { uiLang: Lang }) {
  const s = strings[uiLang]
  const [items, setItems] = useState<Item[]>([])
  const [busy, setBusy] = useState(false)
  const [resolved, setResolved] = useState<Set<number>>(new Set())
  const [handoffAsk, setHandoffAsk] = useState(false)
  const [handoffBusy, setHandoffBusy] = useState(false)
  const sessionId = useRef<string | null>(null)
  // Exact turnover, kept only while the estimator asks an eligibility question; never persisted.
  const turnover = useRef<string | null>(null)
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [items])

  const push = (...add: Item[]) => setItems((prev) => [...prev.filter((i) => i.kind !== 'pending'), ...add])

  const run = useCallback(async (pendingLabel: string, call: () => Promise<Answer>, origin: Origin,
    retry?: () => void) => {
    setBusy(true)
    setItems((prev) => [...prev, { id: nextId++, kind: 'pending', label: pendingLabel }])
    try {
      const answer = await call()
      if (answer.session_id) sessionId.current = answer.session_id
      push({ id: nextId++, kind: 'answer', answer, origin })
      return answer
    } catch (e) {
      push({ id: nextId++, kind: 'error', message: errorMessage(e, s, uiLang), retry })
      return null
    } finally {
      setBusy(false)
    }
  }, [s, uiLang])

  const sendText = useCallback((text: string, source: InputSource = 'text') => {
    const go = () => run(s.sending, () => ask({ sessionId: sessionId.current, text, inputSource: source }), 'ask', go)
    push({ id: nextId++, kind: 'user', text, source })
    void go()
  }, [run, s])

  const runEstimate = useCallback(async (value: string, facts?: Record<string, string | boolean>) => {
    turnover.current = value
    const a = await run(s.sending, () => estimate({ sessionId: sessionId.current, annualTurnover: value, lang: uiLang, facts }), 'estimate')
    if (!a || a.status !== 'clarify') turnover.current = null
  }, [run, s, uiLang])

  const onEstimate = (value: string) => {
    const shown = Number(value).toLocaleString(uiLang === 'ar' ? 'ar-EG-u-nu-latn' : 'en-US', { maximumFractionDigits: 2 })
    push({ id: nextId++, kind: 'user', text: `${s.estimatorLabel}: ${shown}`, source: 'estimate' })
    void runEstimate(value)
  }

  const onOption = (item: Extract<Item, { kind: 'answer' }>, index: number) => {
    const q = item.answer.clarifying_question
    if (!q) return
    const label = q.options[index]
    if (q.fact && index < q.values.length) {
      const value = q.values[index]
      push({ id: nextId++, kind: 'user', text: label, source: 'text', fromOption: true })
      if (item.origin === 'estimate' && turnover.current) {
        void runEstimate(turnover.current, { [q.fact]: value })
      } else {
        void run(s.sending, () => ask({ sessionId: sessionId.current, answer: { fact: q.fact!, value } }), 'ask')
      }
    } else {
      sendText(label)
    }
  }

  const onHandoff = async () => {
    const sid = sessionId.current
    if (!sid) return
    // Last question the user typed, said or confirmed — never an estimator entry (it holds the turnover).
    const lastQ = [...items].reverse().find((i) => i.kind === 'user' && i.source !== 'estimate' && !i.fromOption)
    setHandoffBusy(true)
    try {
      const info = await requestHandoff(sid, lastQ && lastQ.kind === 'user' ? lastQ.text : null, uiLang)
      setHandoffAsk(false)
      push({ id: nextId++, kind: 'handoff', handoffId: info.handoff_id, sid, info })
    } catch (e) {
      setHandoffAsk(false)
      push({ id: nextId++, kind: 'error', message: errorMessage(e, s, uiLang) })
    } finally {
      setHandoffBusy(false)
    }
  }

  const onVoice = (audio: Blob) => {
    void run(s.processingVoice, () => sendVoice(audio, sessionId.current, uiLang), 'intake')
  }
  const onFile = (file: File) => {
    void run(s.processingDoc, () => sendDocument(file, sessionId.current, uiLang), 'intake')
  }

  const lastAnswerId = [...items].reverse().find((i) => i.kind === 'answer')?.id
  const last = items[items.length - 1]
  const showEstimator = !busy && last?.kind === 'answer' && last.origin === 'ask' && last.answer.offer_estimator
  const hasHandoff = items.some((i) => i.kind === 'handoff' || (i.kind === 'answer' && i.answer.handoff_id))
  const showHandoffButton = !busy && !hasHandoff && last?.kind === 'answer' && !!last.answer.session_id
    && ['answered', 'clarify', 'out_of_scope'].includes(last.answer.status)

  return (
    <div className="flex flex-col gap-4">
      {items.length === 0 && <Welcome s={s} onStarter={(q) => sendText(q)} disabled={busy} />}

      <ol className="flex flex-col gap-3" aria-live="polite" aria-relevant="additions">
        {items.map((item) => {
          if (item.kind === 'user') {
            return (
              <li key={item.id} className="self-end max-w-[85%]">
                <p className="sr-only">{s.you}:</p>
                <p dir="auto" className="rounded-2xl rounded-se-md bg-navy text-white px-4 py-2.5 whitespace-pre-wrap leading-relaxed">
                  {item.text}
                </p>
              </li>
            )
          }
          if (item.kind === 'handoff') {
            return (
              <li key={item.id} className="self-stretch">
                <HandoffStatus id={item.handoffId} sessionId={item.sid} uiLang={uiLang} initial={item.info} />
              </li>
            )
          }
          if (item.kind === 'pending') {
            return (
              <li key={item.id} className="self-start" role="status" aria-busy="true">
                <span className="inline-flex items-center gap-2 rounded-2xl bg-white ring-1 ring-slate-200 px-4 py-3 text-slate-600">
                  <span className="flex gap-1" aria-hidden="true">
                    <span className="size-2 rounded-full bg-teal animate-bounce" />
                    <span className="size-2 rounded-full bg-teal animate-bounce [animation-delay:120ms]" />
                    <span className="size-2 rounded-full bg-teal animate-bounce [animation-delay:240ms]" />
                  </span>
                  {item.label}
                </span>
              </li>
            )
          }
          if (item.kind === 'error') {
            return (
              <li key={item.id} role="alert"
                className="self-start flex flex-wrap items-center gap-3 rounded-2xl bg-red-50 text-red-900 ring-1 ring-red-200 px-4 py-3">
                <span>{item.message}</span>
                {item.retry && item.id === last?.id && (
                  <button type="button" onClick={() => { setItems((p) => p.filter((i) => i.id !== item.id)); item.retry!() }}
                    className="min-h-11 rounded-xl border border-red-300 px-3 font-semibold hover:bg-red-100">
                    {s.retry}
                  </button>
                )}
              </li>
            )
          }
          const a = item.answer
          if (a.status === 'confirm_transcript' || a.status === 'confirm_document') {
            const active = item.id === lastAnswerId && !resolved.has(item.id) && !busy
            return (
              <li key={item.id} className="self-stretch">
                <ConfirmCard answer={a} uiLang={uiLang} active={active}
                  onConfirm={(text) => {
                    setResolved((r) => new Set(r).add(item.id))
                    sendText(text, a.status === 'confirm_transcript' ? 'voice' : 'document')
                  }}
                  onCancel={() => setResolved((r) => new Set(r).add(item.id))} />
              </li>
            )
          }
          return (
            <li key={item.id} className="self-stretch">
              <p className="sr-only">{s.assistant}:</p>
              <AnswerCard answer={a} interactive={item.id === lastAnswerId && !busy}
                onOption={(i) => onOption(item, i)} onSuggested={(q) => sendText(q)} />
            </li>
          )
        })}
      </ol>

      {showEstimator && <EstimatorCard uiLang={uiLang} disabled={busy} onSubmit={onEstimate} />}
      {showHandoffButton && !handoffAsk && (
        <button type="button" onClick={() => setHandoffAsk(true)} data-testid="handoff-ask"
          className="self-start inline-flex min-h-11 items-center gap-2 rounded-xl px-3 text-sm font-semibold text-navy-700 ring-1 ring-navy/20 bg-white hover:bg-navy/5">
          <UserIcon className="size-5" />{s.handoffAsk}
        </button>
      )}
      {showHandoffButton && handoffAsk && (
        <section className="rounded-2xl bg-white ring-2 ring-navy/20 p-4 space-y-3" aria-labelledby="handoff-confirm-title">
          <h3 id="handoff-confirm-title" className="font-bold">{s.handoffConfirmTitle}</h3>
          <p className="text-sm leading-relaxed text-slate-700">{s.handoffConfirmBody}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={handoffBusy} onClick={() => void onHandoff()} data-testid="handoff-confirm"
              className="min-h-11 rounded-xl bg-navy px-4 font-semibold text-white hover:bg-navy-700 disabled:opacity-60">
              {s.handoffConfirm}
            </button>
            <button type="button" disabled={handoffBusy} onClick={() => setHandoffAsk(false)}
              className="min-h-11 rounded-xl px-4 font-semibold ring-1 ring-slate-300 hover:bg-slate-50">
              {s.handoffCancel}
            </button>
          </div>
        </section>
      )}
      <div ref={endRef} />

      <div className="sticky bottom-0 -mx-4 px-4 pt-2 pb-[max(0.75rem,env(safe-area-inset-bottom))] bg-gradient-to-t from-surface via-surface to-surface/0">
        <InputBar uiLang={uiLang} busy={busy} onText={(t) => sendText(t)} onVoice={onVoice} onFile={onFile} />
      </div>
    </div>
  )
}
