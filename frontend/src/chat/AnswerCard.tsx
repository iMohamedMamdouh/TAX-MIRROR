import type { Answer, ConditionResult } from '../api/types'
import { fmt, strings } from '../i18n/strings'
import { ClockIcon, InfoIcon, LinkIcon, ShieldIcon, UserIcon } from './Icons'
import { ExportBar } from './ExportBar'
import { HandoffStatus } from './HandoffStatus'
import { LetterSection } from './LetterSection'
import { ListenButton } from './ListenButton'

const CHIP: Record<ConditionResult, string> = {
  met: 'bg-emerald-50 text-emerald-800 ring-emerald-600/30',
  not_met: 'bg-red-50 text-red-800 ring-red-600/30',
  unknown: 'bg-slate-100 text-slate-700 ring-slate-500/30',
  needs_review: 'bg-amber-50 text-amber-900 ring-amber-600/40',
}
const DOT: Record<ConditionResult, string> = {
  met: 'bg-emerald-600', not_met: 'bg-red-600', unknown: 'bg-slate-400', needs_review: 'bg-amber-500',
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-4">
      <h3 className="text-sm font-bold text-navy-700 mb-2">{title}</h3>
      {children}
    </section>
  )
}

export function RedactionBanner({ text }: { text: string }) {
  return (
    <p className="flex items-start gap-2 rounded-xl bg-teal/10 text-teal-800 px-3 py-2 text-sm" role="note">
      <ShieldIcon className="size-5 shrink-0 mt-0.5" />
      <span>{text}</span>
    </p>
  )
}

export function DeadlineBadge({ deadline, lang }: { deadline: Answer['deadline']; lang: Answer['language'] }) {
  const s = strings[lang]
  if (!deadline.date && !deadline.expired) return null
  const expired = deadline.expired
  const urgent = !expired && deadline.days_left !== null && deadline.days_left <= 30
  const cls = expired
    ? 'bg-red-600 text-white'
    : urgent ? 'bg-gold text-navy' : 'bg-navy text-white'
  const label = expired
    ? s.expired
    : deadline.days_left === 0 ? s.dayLeft : deadline.days_left !== null ? fmt(s.daysLeft, { n: deadline.days_left }) : ''
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-sm font-semibold ${cls}`}>
      <ClockIcon className="size-4" />
      <span>{s.deadline}: <bdi>{deadline.date ?? '—'}</bdi></span>
      {label && <span aria-hidden="true">·</span>}
      {label && <span>{label}</span>}
    </span>
  )
}

interface Props {
  answer: Answer
  interactive: boolean
  onOption: (index: number) => void
  onSuggested: (q: string) => void
}

export function AnswerCard({ answer: a, interactive, onOption, onSuggested }: Props) {
  const s = strings[a.language]
  const dir = a.language === 'ar' ? 'rtl' : 'ltr'
  const q = a.clarifying_question
  const isHandoff = a.status === 'handoff'
  const isOut = a.status === 'out_of_scope'
  return (
    <article dir={dir} lang={a.language}
      className="rounded-2xl rounded-ss-md bg-white shadow-sm ring-1 ring-slate-200 p-4 sm:p-5 space-y-3">
      {a.degraded_mode && (
        <p className="flex items-start gap-2 rounded-lg bg-slate-100 text-slate-700 px-3 py-2 text-xs">
          <InfoIcon className="size-4 shrink-0 mt-0.5" />
          <span>{s.degraded}</span>
        </p>
      )}
      {a.redaction_notice && <RedactionBanner text={a.redaction_notice} />}

      {(a.deadline.date || a.deadline.expired) && <DeadlineBadge deadline={a.deadline} lang={a.language} />}

      <p className={`leading-relaxed text-[1.02rem] whitespace-pre-line ${isOut ? 'text-slate-700' : ''}`}>
        {a.summary}
      </p>

      {a.speech && <ListenButton key={a.speech.token ?? a.speech.text} speech={a.speech} />}

      {a.letter && <LetterSection letter={a.letter} lang={a.language} />}

      {a.estimate && (
        <section className="rounded-xl bg-gradient-to-br from-navy to-navy-700 text-white p-4">
          <dl className="grid grid-cols-2 gap-3 text-sm">
            <div><dt className="text-white/70">{s.bracket}</dt><dd className="font-semibold"><bdi>{a.estimate.bracket}</bdi></dd></div>
            <div><dt className="text-white/70">{s.rate}</dt><dd className="font-semibold"><bdi>{a.estimate.rate}</bdi></dd></div>
            <div className="col-span-2">
              <dt className="text-white/70">{s.estimatedTax}</dt>
              <dd className="text-3xl font-bold text-gold">
                <bdi>{a.estimate.amount.toLocaleString(a.language === 'ar' ? 'ar-EG-u-nu-latn' : 'en-US', { maximumFractionDigits: 2 })}</bdi>{' '}
                <span className="text-base font-semibold">{s.currency}</span>
              </dd>
            </div>
          </dl>
          <p className="mt-3 text-sm font-semibold text-gold">{a.estimate.notice}</p>
        </section>
      )}

      {a.conditions.length > 0 && (
        <Section title={s.conditions}>
          <ul className="space-y-2">
            {a.conditions.map((c, i) => (
              <li key={i} className="rounded-xl bg-surface p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold">{c.label}</span>
                  <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-bold ring-1 ring-inset ${CHIP[c.result]}`}>
                    <span className={`size-2 rounded-full ${DOT[c.result]}`} aria-hidden="true" />
                    {s[`status_${c.result}`]}
                  </span>
                </div>
                {c.explanation && <p className="mt-1 text-sm text-slate-600">{c.explanation}</p>}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {a.alternatives.length > 0 && (
        <Section title={s.alternatives}>
          <ul className="space-y-2">
            {a.alternatives.map((alt) => (
              <li key={alt.rule_id} className="rounded-xl border-s-4 border-gold bg-gold/10 p-3">
                <p className="font-semibold">{alt.title}</p>
                {alt.why && <p className="text-sm text-slate-700 mt-1">{alt.why}</p>}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {a.documents.length > 0 && (
        <Section title={s.documents}>
          <ul className="list-disc ps-5 space-y-1">{a.documents.map((d, i) => <li key={i}>{d}</li>)}</ul>
        </Section>
      )}

      {a.steps.length > 0 && (
        <Section title={s.steps}>
          <ol className="list-decimal ps-5 space-y-1">{a.steps.map((d, i) => <li key={i}>{d}</li>)}</ol>
        </Section>
      )}

      {q && q.options.length > 0 && (
        <fieldset className="mt-2" disabled={!interactive}>
          <legend className="sr-only">{q.text}</legend>
          <div className="flex flex-wrap gap-2">
            {q.options.map((opt, i) => (
              <button key={i} type="button" data-testid="clarify-option" onClick={() => onOption(i)}
                className="min-h-11 rounded-xl border-2 border-teal-700 px-4 py-2 font-semibold text-teal-800 hover:bg-teal/10 disabled:opacity-50 disabled:cursor-not-allowed">
                {opt}
              </button>
            ))}
          </div>
        </fieldset>
      )}

      {isHandoff && (a.handoff_id && a.session_id ? (
        <HandoffStatus id={a.handoff_id} sessionId={a.session_id} uiLang={a.language} />
      ) : (
        <section className="rounded-xl bg-navy/5 ring-1 ring-navy/15 p-4 flex gap-3">
          <UserIcon className="size-6 shrink-0 text-navy-700" />
          <div>
            <h3 className="font-bold">{s.handoffTitle}</h3>
            <p className="text-sm mt-1">{s.handoffPending}</p>
          </div>
        </section>
      ))}

      {a.citations.length > 0 && (
        <Section title={s.sources}>
          <div className="space-y-2">
            {a.citations.map((c, i) => (
              <details key={i} className="group rounded-xl ring-1 ring-slate-200 open:bg-surface">
                <summary className="cursor-pointer list-none flex items-center justify-between gap-2 p-3 min-h-11 font-semibold text-sm">
                  <span>{c.title}{c.article ? ` — ${c.article}` : ''}</span>
                  <span className="text-slate-400 transition-transform group-open:rotate-180" aria-hidden="true">▾</span>
                </summary>
                <div className="px-3 pb-3 text-sm space-y-1">
                  {c.article && <p>{s.article}: {c.article}</p>}
                  {c.effective_date && <p>{s.effectiveDate}: <bdi>{c.effective_date}</bdi></p>}
                  {c.url && (
                    <a href={c.url} target="_blank" rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-teal-800 underline underline-offset-4 min-h-11">
                      <LinkIcon className="size-4" /> {s.openSource}
                    </a>
                  )}
                </div>
              </details>
            ))}
          </div>
        </Section>
      )}

      <ExportBar answer={a} />

      {a.suggested_questions.length > 0 && interactive && (
        <Section title={s.suggested}>
          <div className="flex flex-wrap gap-2">
            {a.suggested_questions.map((sq) => (
              <button key={sq} type="button" onClick={() => onSuggested(sq)}
                className="min-h-11 rounded-full bg-teal/10 px-4 py-2 text-sm font-semibold text-teal-900 hover:bg-teal/20 text-start">
                {sq}
              </button>
            ))}
          </div>
        </Section>
      )}

      <p className="pt-2 border-t border-slate-100 text-xs text-slate-500">{a.disclaimer}</p>
    </article>
  )
}
