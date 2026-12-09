import { useCallback, useEffect, useState } from 'react'
import { readHandoff, type HandoffInfo } from '../api/client'
import { fmt, strings, type Lang } from '../i18n/strings'
import { saveHandoff } from '../lib/handoffs'
import { UserIcon } from './Icons'

const POLL_MS = 15000

/** Request number, status, and the staff reply once there is one (polled while visible). */
export function HandoffStatus({ id, sessionId, uiLang, initial }: {
  id: string
  sessionId: string
  uiLang: Lang
  initial?: HandoffInfo | null
}) {
  const s = strings[uiLang]
  const [info, setInfo] = useState<HandoffInfo | null>(initial ?? null)

  useEffect(() => { saveHandoff(id, sessionId) }, [id, sessionId])

  const check = useCallback(async () => {
    try {
      setInfo(await readHandoff(id, sessionId))
    } catch {
      /* keep the last known state; a later poll retries */
    }
  }, [id, sessionId])

  const done = info?.status === 'answered' || info?.status === 'content_gap'
  useEffect(() => {
    if (done) return
    const first = window.setTimeout(() => void check(), 0)
    const t = window.setInterval(() => { if (!document.hidden) void check() }, POLL_MS)
    return () => { window.clearTimeout(first); window.clearInterval(t) }
  }, [check, done])

  const status = info?.status ?? 'new'
  return (
    <section className="rounded-xl bg-navy/5 ring-1 ring-navy/15 p-4 flex gap-3" data-testid="handoff-status">
      <UserIcon className="size-6 shrink-0 text-navy-700" />
      <div className="min-w-0 flex-1 space-y-2">
        <h3 className="font-bold">{s.handoffTitle}</h3>
        <p className="text-sm">{fmt(s.handoffSent, { id })}</p>
        {status === 'answered' && info?.reply ? (
          <div className="rounded-xl bg-white ring-1 ring-teal/40 p-3" data-testid="handoff-reply">
            <p className="text-sm font-bold text-teal-800">{s.handoffStatus_answered}</p>
            <p dir="auto" className="mt-1 whitespace-pre-wrap leading-relaxed">{info.reply}</p>
            {info.replied_at && (
              <p className="mt-2 text-xs text-slate-600">
                {s.handoffRepliedAt}: <bdi>{new Date(info.replied_at).toLocaleString(uiLang === 'ar' ? 'ar-EG-u-nu-latn' : 'en-GB')}</bdi>
              </p>
            )}
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-sm text-slate-700" role="status">{s[`handoffStatus_${status === 'answered' ? 'new' : status}`]}</p>
            {!done && (
              <button type="button" onClick={() => void check()}
                className="min-h-11 rounded-lg px-3 text-sm font-semibold text-teal-800 underline underline-offset-4">
                {s.handoffCheck}
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  )
}
