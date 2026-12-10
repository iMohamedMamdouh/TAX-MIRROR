import { lazy, Suspense, useEffect, useState } from 'react'
import { Chat } from './chat/Chat'
import { strings, type Lang } from './i18n/strings'
import { navigate, usePath } from './lib/router'
import { LegalPage } from './pages/Legal'
import { EmbedDemo } from './pages/EmbedDemo'

// Staff console: separate chunk, never downloaded by the public chat.
const StaffApp = lazy(() => import('./staff/StaffApp'))

// ?embed=1: the chat runs inside the widget's iframe (compact header, links open in a new tab).
const params = new URLSearchParams(window.location.search)
const EMBED = params.get('embed') === '1'

function initialLang(): Lang {
  const asked = params.get('lang')
  if (EMBED && (asked === 'ar' || asked === 'en')) return asked
  const saved = localStorage.getItem('tm-lang')
  return saved === 'en' || saved === 'ar' ? saved : 'ar'
}

export default function App() {
  const path = usePath()
  if (path === '/staff' || path.startsWith('/staff/')) {
    return <Suspense fallback={null}><StaffApp /></Suspense>
  }
  if (path === '/dashboard') {
    return <Suspense fallback={null}><StaffApp initialTab="dashboard" /></Suspense>
  }
  if (path === '/embed-demo') return <EmbedDemo />
  return <PublicApp path={path} />
}

function PublicApp({ path }: { path: string }) {
  const [lang, setLang] = useState<Lang>(initialLang)
  const [chatKey, setChatKey] = useState(0)
  const t = strings[lang]

  useEffect(() => {
    document.documentElement.lang = lang
    document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr'
    localStorage.setItem('tm-lang', lang) // UI preference only
    document.title = path === '/privacy' ? `${t.footerPrivacy} — ${t.brand}`
      : path === '/terms' ? `${t.footerTerms} — ${t.brand}` : `${t.brand} — TAX MIRROR`
  }, [lang, path, t])

  const page = path === '/privacy' ? 'privacy' : path === '/terms' ? 'terms' : 'chat'
  const link = (to: string, label: string) => EMBED ? (
    <a href={to} target="_blank" rel="noopener" className="inline-flex min-h-11 items-center underline underline-offset-4 hover:text-navy">{label}</a>
  ) : (
    <a href={to} onClick={(e) => { e.preventDefault(); navigate(to) }}
      className="inline-flex min-h-11 items-center underline underline-offset-4 hover:text-navy">{label}</a>
  )

  return (
    <div className="min-h-dvh flex flex-col">
      <a href="#question" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:m-2 focus:rounded-lg focus:bg-white focus:px-4 focus:py-2">
        {t.skipToInput}
      </a>
      <header className="bg-navy text-white sticky top-0 z-10 shadow">
        <div className={`mx-auto max-w-3xl flex items-center gap-3 ${EMBED ? 'px-3 py-1.5' : 'px-4 py-2.5'}`}>
          <a href="/" onClick={(e) => { e.preventDefault(); navigate('/') }} className="flex flex-1 items-center gap-3 min-w-0">
            <img src="/logo-light.svg" alt="" width="40" height="40" className={EMBED ? 'size-8 shrink-0' : 'size-10 shrink-0'} />
            <span className="min-w-0">
              <span className="block text-lg font-bold leading-tight truncate">{t.brand}</span>
              {!EMBED && <span className="block text-xs text-teal truncate">{t.tagline}</span>}
            </span>
          </a>
          {page === 'chat' && (
            <button type="button" onClick={() => setChatKey((k) => k + 1)}
              className="hidden sm:inline-flex min-h-11 items-center rounded-lg px-3 text-sm hover:bg-white/10">
              {t.newChat}
            </button>
          )}
          <button type="button" onClick={() => setLang(lang === 'ar' ? 'en' : 'ar')} aria-label={t.langToggleLabel}
            lang={lang === 'ar' ? 'en' : 'ar'}
            className="min-h-11 rounded-lg border border-white/30 px-3 text-sm font-semibold hover:bg-white/10">
            {t.langToggle}
          </button>
          {EMBED && (
            <button type="button" aria-label={t.embedClose} title={t.embedClose}
              onClick={() => window.parent.postMessage({ type: 'tax-mirror:close' }, '*')}
              className="min-h-11 min-w-11 rounded-lg text-xl leading-none hover:bg-white/10">×</button>
          )}
        </div>
      </header>

      <main className="flex-1 mx-auto w-full max-w-3xl px-4 pt-5">
        {page === 'chat' ? <Chat key={chatKey} uiLang={lang} /> : <LegalPage kind={page} lang={lang} />}
        {EMBED && (
          <p className="pb-2 text-center text-xs">
            <a href="/" target="_blank" rel="noopener" className="inline-flex min-h-11 items-center underline underline-offset-4">{t.embedOpenFull}</a>
          </p>
        )}
      </main>

      <footer className="mx-auto w-full max-w-3xl px-4 py-4 text-xs text-slate-600 flex flex-wrap items-center gap-x-4 gap-y-1">
        {link('/privacy', t.footerPrivacy)}
        {link('/terms', t.footerTerms)}
        <span>{t.footerNote}</span>
      </footer>
    </div>
  )
}
