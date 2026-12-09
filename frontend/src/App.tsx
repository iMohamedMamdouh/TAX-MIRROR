import { useEffect, useState } from 'react'
import { ChatPlaceholder } from './chat/ChatPlaceholder'
import { strings, type Lang } from './i18n/strings'

export default function App() {
  const [lang, setLang] = useState<Lang>('ar')
  const t = strings[lang]

  useEffect(() => {
    document.documentElement.lang = lang
    document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr'
  }, [lang])

  return (
    <div className="min-h-dvh flex flex-col">
      <header className="bg-navy text-white">
        <div className="mx-auto max-w-3xl px-4 py-3 flex items-center gap-3">
          <img src="/favicon.svg" alt="" className="size-9" />
          <div className="flex-1">
            <h1 className="text-lg font-bold leading-tight">{t.brand}</h1>
            <p className="text-xs text-teal">{t.tagline}</p>
          </div>
          <button
            type="button"
            onClick={() => setLang(lang === 'ar' ? 'en' : 'ar')}
            className="rounded-lg border border-white/30 px-3 py-2 text-sm hover:bg-white/10 min-h-11"
          >
            {t.langToggle}
          </button>
        </div>
      </header>
      <main className="flex-1 mx-auto w-full max-w-3xl px-4 py-6">
        <ChatPlaceholder t={t} />
      </main>
      <footer className="mx-auto max-w-3xl px-4 pb-6 text-xs text-slate-500">{t.disclaimer}</footer>
    </div>
  )
}
