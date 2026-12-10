import { deadlineIcsUrl } from '../api/client'
import type { Letter, Lang } from '../api/types'
import { fmt, strings } from '../i18n/strings'
import { CalendarIcon, InfoIcon, MailIcon } from './Icons'

/** The deterministic reading of an uploaded letter: type, what to do, dates (as read; check the original). */
export function LetterSection({ letter, lang }: { letter: Letter; lang: Lang }) {
  const s = strings[lang]
  return (
    <section className="rounded-xl bg-navy/5 ring-1 ring-navy/15 p-4 space-y-3" data-testid="letter">
      <h3 className="flex items-center gap-2 font-bold text-navy-700">
        <MailIcon className="size-5" /> {s.letterTitle}
      </h3>
      <div>
        <p className="text-xs font-semibold text-slate-600">{s.letterType}</p>
        {letter.labels.length > 0 ? (
          <ul className="mt-1 flex flex-wrap gap-2">
            {letter.labels.map((l) => (
              <li key={l} className="rounded-full bg-white ring-1 ring-navy/20 px-3 py-1 text-sm font-semibold">{l}</li>
            ))}
          </ul>
        ) : <p className="text-sm">{s.letterTypeUnknown}</p>}
      </div>
      {letter.actions.length > 0 && (
        <div>
          <p className="text-xs font-semibold text-slate-600">{s.letterActions}</p>
          <ul className="mt-1 list-disc ps-5 space-y-1 text-sm">{letter.actions.map((a) => <li key={a}>{a}</li>)}</ul>
        </div>
      )}
      {letter.periods.length > 0 && (
        <p className="text-sm"><span className="font-semibold">{s.letterPeriods}:</span> {letter.periods.join(lang === 'ar' ? '، ' : ', ')}</p>
      )}
      {letter.dates.length > 0 && (
        <div>
          <p className="text-xs font-semibold text-slate-600">{s.letterDates}</p>
          <ul className="mt-1 space-y-2">
            {letter.dates.map((d) => (
              <li key={d.date} className="rounded-lg bg-white p-2 ring-1 ring-slate-200">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold"><bdi>{d.date}</bdi>
                    <span className="ms-2 text-xs font-normal text-slate-600">
                      {d.passed ? s.letterPassed : d.days_left === 0 ? s.letterToday : fmt(s.letterDaysLeft, { n: d.days_left ?? 0 })}
                    </span>
                  </span>
                  {!d.passed && (
                    <a href={deadlineIcsUrl({ date: d.date, lang })} download
                      className="inline-flex min-h-11 items-center gap-1 rounded-lg px-2 text-sm font-semibold text-teal-800 underline underline-offset-4">
                      <CalendarIcon className="size-4" /> {s.addToCalendar}
                    </a>
                  )}
                </div>
                {d.context && <p className="mt-1 text-xs text-slate-500 line-clamp-2">«{d.context}»</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {letter.notice && (
        <p className="flex items-start gap-2 text-xs text-amber-900 bg-amber-50 rounded-lg px-3 py-2">
          <InfoIcon className="size-4 shrink-0 mt-0.5" /><span>{letter.notice}</span>
        </p>
      )}
    </section>
  )
}
