import { useEffect, useState } from 'react'
import type { Strings } from '../i18n/strings'

type Health = 'checking' | 'ok' | 'down'

export function ChatPlaceholder({ t }: { t: Strings }) {
  const [health, setHealth] = useState<Health>('checking')

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then((d) => setHealth(d.status === 'ok' ? 'ok' : 'down'))
      .catch(() => setHealth('down'))
  }, [])

  return (
    <div className="space-y-4">
      <section className="rounded-2xl bg-white shadow-sm ring-1 ring-slate-200 p-5">
        <h2 className="text-xl font-bold mb-2">{t.welcomeTitle}</h2>
        <p className="leading-relaxed">{t.welcomeBody}</p>
        <p className="mt-3 rounded-lg bg-teal/10 text-teal-700 px-3 py-2 text-sm">🛡️ {t.noPii}</p>
        <p className="mt-2 text-sm text-slate-500">{t.notOfficial}</p>
      </section>

      <p className="text-sm text-slate-600" role="status">
        {t.backend}:{' '}
        <span className={health === 'ok' ? 'text-teal-700 font-semibold' : 'text-red-700 font-semibold'}>
          {health === 'checking' ? '…' : health === 'ok' ? t.ok : t.down}
        </span>
      </p>

      <div className="rounded-xl border border-dashed border-gold/60 bg-gold/5 p-3 text-sm">{t.comingSoon}</div>

      <form className="flex gap-2" onSubmit={(e) => e.preventDefault()}>
        <label htmlFor="q" className="sr-only">
          {t.placeholder}
        </label>
        <input
          id="q"
          disabled
          placeholder={t.placeholder}
          className="flex-1 rounded-xl border border-slate-300 bg-white px-4 py-3 min-h-12 disabled:opacity-60"
        />
        <button type="submit" disabled className="rounded-xl bg-navy text-white px-5 min-h-12 disabled:opacity-60">
          {t.send}
        </button>
      </form>
    </div>
  )
}
