import { lazy, Suspense, useEffect, useState } from 'react'
import { api, getToken, login, onUnauthorized, ROLE_LABEL, roleAtLeast, setToken, type StaffUser } from './api'
import { Checklist } from './Checklist'
import { Inbox } from './Inbox'
import { Reviews } from './Reviews'
import { Search } from './Search'
import { btnPrimary, ErrorNote, input } from './ui'
import { Users } from './Users'

// Recharts is heavy: only load it when the dashboard tab opens.
const Dashboard = lazy(() => import('./Dashboard'))
const Updates = lazy(() => import('./Updates'))

type Tab = 'inbox' | 'search' | 'checklist' | 'reviews' | 'users' | 'dashboard' | 'updates'

function Login({ onDone }: { onDone: (u: StaffUser) => void }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null)
    try {
      const r = await login(email, password)
      setToken(r.token)
      onDone(r.user)
    } catch (ex) {
      setErr((ex as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="mx-auto max-w-sm rounded-2xl bg-white ring-1 ring-slate-200 shadow-sm p-6 space-y-4 mt-10">
      <div className="flex items-center gap-3">
        <img src="/logo.svg" alt="" className="size-12" />
        <h1 className="text-xl font-bold">دخول الموظفين</h1>
      </div>
      <label className="block text-sm font-semibold">البريد الإلكتروني
        <input type="email" required dir="ltr" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} className={`${input} mt-1`} />
      </label>
      <label className="block text-sm font-semibold">كلمة المرور
        <input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} className={`${input} mt-1`} />
      </label>
      <button type="submit" disabled={busy} className={`${btnPrimary} w-full`}>{busy ? 'جارٍ الدخول…' : 'دخول'}</button>
      <ErrorNote text={err} />
    </form>
  )
}

export default function StaffApp({ initialTab = 'inbox' }: { initialTab?: Tab }) {
  const [user, setUser] = useState<StaffUser | null>(null)
  const [checking, setChecking] = useState(() => getToken() !== null)
  const [tab, setTab] = useState<Tab>(initialTab)

  useEffect(() => {
    document.documentElement.lang = 'ar'
    document.documentElement.dir = 'rtl'
    document.title = 'وحدة الموظفين — TAX MIRROR'
    const out = () => setUser(null)
    onUnauthorized.addEventListener('logout', out)
    if (getToken()) {
      void api<StaffUser>('/me').then(setUser).catch(() => setUser(null)).finally(() => setChecking(false))
    }
    return () => onUnauthorized.removeEventListener('logout', out)
  }, [])

  const logout = () => { setToken(null); setUser(null) }

  const tabs: { id: Tab; label: string; show: boolean }[] = user ? [
    { id: 'dashboard', label: 'لوحة المؤشرات', show: true },
    { id: 'inbox', label: 'الطلبات الواردة', show: true },
    { id: 'search', label: 'بحث سريع', show: true },
    { id: 'checklist', label: 'فحص الحالة وقالب الرد', show: true },
    { id: 'reviews', label: 'المراجعة', show: roleAtLeast(user.role, 'reviewer') },
    { id: 'updates', label: 'تحديث القواعد', show: roleAtLeast(user.role, 'reviewer') },
    { id: 'users', label: 'المستخدمون', show: roleAtLeast(user.role, 'admin') },
  ] : []

  return (
    <div className="min-h-dvh" dir="rtl" lang="ar">
      <header className="bg-navy text-white">
        <div className="mx-auto max-w-6xl px-4 py-2.5 flex flex-wrap items-center gap-3">
          <img src="/logo-light.svg" alt="" className="size-9" />
          <p className="flex-1 font-bold">مرآة الضرائب — وحدة الموظفين</p>
          {user && (
            <>
              <span className="text-sm text-white/80">{user.display_name || user.email} · {ROLE_LABEL[user.role]}</span>
              <button type="button" onClick={logout} className="min-h-11 rounded-lg border border-white/30 px-3 text-sm hover:bg-white/10">خروج</button>
            </>
          )}
        </div>
        {user && (
          <nav aria-label="أقسام وحدة الموظفين" className="mx-auto max-w-6xl px-4 flex gap-1 overflow-x-auto">
            {tabs.filter((t) => t.show).map((t) => (
              <button key={t.id} type="button" onClick={() => setTab(t.id)} aria-current={tab === t.id ? 'page' : undefined}
                className={`min-h-11 whitespace-nowrap px-3 text-sm font-semibold border-b-4 ${tab === t.id ? 'border-teal text-white' : 'border-transparent text-white/75 hover:text-white'}`}>
                {t.label}
              </button>
            ))}
          </nav>
        )}
      </header>
      <main className="mx-auto max-w-6xl px-4 py-5">
        {checking ? <p className="text-sm text-slate-600">…</p>
          : !user ? <Login onDone={setUser} />
          : tab === 'inbox' ? <Inbox />
          : tab === 'search' ? <Search />
          : tab === 'checklist' ? <Checklist />
          : tab === 'reviews' ? <Reviews />
          : tab === 'updates' && roleAtLeast(user.role, 'reviewer') ? <Suspense fallback={<p className="text-sm text-slate-600">…</p>}><Updates /></Suspense>
          : tab === 'dashboard' ? <Suspense fallback={<p className="text-sm text-slate-600">…</p>}><Dashboard role={user.role} /></Suspense>
          : <Users me={user} />}
      </main>
    </div>
  )
}
