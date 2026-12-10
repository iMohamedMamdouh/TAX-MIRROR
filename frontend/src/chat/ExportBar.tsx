import { useState } from 'react'
import { ApiError, deadlineIcsUrl, downloadReport } from '../api/client'
import type { Answer } from '../api/types'
import { strings } from '../i18n/strings'
import { CalendarIcon, DownloadIcon } from './Icons'

/** Readiness report PDF + deadline calendar file. Both are rebuilt on the server from the engine. */
export function ExportBar({ answer: a }: { answer: Answer }) {
  const s = strings[a.language]
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const ruleId = a.rule_ids[0]
  if (a.status !== 'answered' || !ruleId || a.conditions.length === 0) return null
  const canCalendar = !!a.deadline.date && !a.deadline.expired

  const report = async () => {
    setBusy(true)
    setError(null)
    try {
      await downloadReport(ruleId, a.session_id, a.language)
    } catch (e) {
      setError(e instanceof ApiError ? e.messages[a.language] ?? s.reportFailed : s.reportFailed)
    } finally {
      setBusy(false)
    }
  }
  const btn = 'inline-flex min-h-11 items-center gap-2 rounded-xl border-2 border-navy/20 px-3 py-2 text-sm font-semibold text-navy hover:bg-navy/5 disabled:opacity-60'
  return (
    <div className="flex flex-wrap gap-2 pt-1" data-testid="exports">
      <button type="button" onClick={report} disabled={busy} className={btn} aria-busy={busy}>
        <DownloadIcon className="size-4" /> {busy ? s.downloadingReport : s.downloadReport}
      </button>
      {canCalendar && (
        <a href={deadlineIcsUrl({ ruleId, lang: a.language })} download className={btn}>
          <CalendarIcon className="size-4" /> {s.addDeadlineToCalendar}
        </a>
      )}
      {error && <p role="alert" className="w-full text-sm text-red-700">{error}</p>}
    </div>
  )
}
