import { useId, useState } from 'react'
import { strings, type Lang } from '../i18n/strings'
import { normalizeTurnover } from '../lib/turnover'
import { CalcIcon } from './Icons'

interface Props {
  uiLang: Lang
  disabled: boolean
  onSubmit: (turnover: string) => void
}

/** Numeric field for the exact turnover. The value lives only in this component's memory. */
export function EstimatorCard({ uiLang, disabled, onSubmit }: Props) {
  const s = strings[uiLang]
  const id = useId()
  const [value, setValue] = useState('')
  const [error, setError] = useState(false)

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const v = normalizeTurnover(value)
    if (v === null) {
      setError(true)
      return
    }
    setError(false)
    onSubmit(v)
  }

  return (
    <form onSubmit={submit} autoComplete="off"
      className="rounded-2xl bg-gold/10 ring-1 ring-gold/50 p-4 sm:p-5 space-y-3">
      <h3 className="flex items-center gap-2 font-bold"><CalcIcon className="size-5 text-gold" /> {s.estimatorTitle}</h3>
      <label htmlFor={id} className="block text-sm font-semibold">{s.estimatorLabel}</label>
      <div className="flex gap-2">
        <input id={id} data-testid="turnover-input" inputMode="decimal" value={value} disabled={disabled} dir="ltr"
          onChange={(e) => { setValue(e.target.value); setError(false) }}
          placeholder={s.estimatorPlaceholder} aria-invalid={error} aria-describedby={`${id}-note`}
          className="flex-1 min-w-0 rounded-xl border border-slate-300 bg-white px-4 min-h-12 text-lg tabular-nums" />
        <button type="submit" data-testid="estimate-submit" disabled={disabled || !value.trim()}
          className="min-h-12 rounded-xl bg-navy px-5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50">
          {s.estimatorSubmit}
        </button>
      </div>
      {error && <p role="alert" className="text-sm font-semibold text-red-700">{s.estimatorInvalid}</p>}
      <p id={`${id}-note`} className="text-xs text-slate-600">🔒 {s.estimatorNote}</p>
    </form>
  )
}
