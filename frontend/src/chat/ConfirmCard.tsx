import { useEffect, useRef, useState } from 'react'
import type { Answer } from '../api/types'
import { fmt, strings, type Lang } from '../i18n/strings'
import { RedactionBanner } from './AnswerCard'

interface Props {
  answer: Answer
  uiLang: Lang
  active: boolean
  onConfirm: (text: string) => void
  onCancel: () => void
}

/** Shows the shielded transcript / OCR text for the user to check and edit before it is sent. */
export function ConfirmCard({ answer: a, uiLang, active, onConfirm, onCancel }: Props) {
  const s = strings[uiLang]
  const [text, setText] = useState(a.extracted_text ?? '')
  const ref = useRef<HTMLTextAreaElement>(null)
  const isVoice = a.status === 'confirm_transcript'
  const warnings = [...(a.extraction?.warnings ?? []), ...(a.extraction?.truncated ? ['truncated'] : [])]

  useEffect(() => {
    if (active) ref.current?.focus()
  }, [active])

  return (
    <article className="rounded-2xl bg-white shadow-sm ring-2 ring-teal/40 p-4 sm:p-5 space-y-3">
      <h3 className="font-bold">{isVoice ? s.confirmTitleVoice : s.confirmTitleDoc}</h3>
      {a.redaction_notice && <RedactionBanner text={a.redaction_notice} />}
      {warnings.map((w) => {
        const key = `warn_${w}` as keyof typeof s
        return typeof s[key] === 'string' ? (
          <p key={w} className="rounded-lg bg-amber-50 text-amber-900 px-3 py-2 text-sm">{s[key] as string}</p>
        ) : null
      })}
      {a.masked_preview && (
        <figure className="space-y-1">
          <img src={a.masked_preview} alt={s.previewAlt}
            className="max-h-72 w-auto rounded-lg ring-1 ring-slate-200 bg-white object-contain" />
          <figcaption className="text-xs text-slate-500">
            {a.extraction?.masked_boxes ? fmt(s.maskedBoxes, { n: a.extraction.masked_boxes }) + ' · ' : ''}
            {s.originalDeleted}
          </figcaption>
        </figure>
      )}
      <label className="block">
        <span className="text-sm font-semibold">{s.confirmEditLabel}</span>
        <textarea ref={ref} value={text} onChange={(e) => setText(e.target.value)} disabled={!active}
          dir="auto" rows={Math.min(8, Math.max(3, text.split('\n').length + 1))} maxLength={2000}
          className="mt-1 w-full rounded-xl border border-slate-300 bg-surface p-3 leading-relaxed disabled:opacity-60" />
      </label>
      {active && (
        <div className="flex flex-wrap gap-2">
          <button type="button" data-testid="confirm-send" disabled={!text.trim()} onClick={() => onConfirm(text.trim())}
            className="min-h-11 rounded-xl bg-navy px-5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50">
            {s.confirmSend}
          </button>
          <button type="button" onClick={onCancel}
            className="min-h-11 rounded-xl border border-slate-300 px-5 font-semibold hover:bg-slate-50">
            {s.confirmCancel}
          </button>
        </div>
      )}
    </article>
  )
}
