import { useCallback, useEffect, useState } from 'react'
import { api, fmtDate, ROLE_LABEL, type Role, type StaffUser } from './api'
import { btnGhost, btnPrimary, Card, ErrorNote, input } from './ui'

export function Users({ me }: { me: StaffUser }) {
  const [users, setUsers] = useState<StaffUser[]>([])
  const [form, setForm] = useState({ email: '', display_name: '', role: 'staff' as Role, password: '' })
  const [err, setErr] = useState<string | null>(null)
  const [ok, setOk] = useState<string | null>(null)
  const load = useCallback(async () => {
    try { setUsers(await api<StaffUser[]>('/users')) } catch (e) { setErr((e as Error).message) }
  }, [])
  useEffect(() => { const t = window.setTimeout(() => void load(), 0); return () => window.clearTimeout(t) }, [load])

  const create = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(null); setOk(null)
    try {
      await api('/users', { method: 'POST', body: form })
      setForm({ email: '', display_name: '', role: 'staff', password: '' })
      setOk('تم إنشاء الحساب.')
      void load()
    } catch (ex) {
      setErr((ex as Error).message)
    }
  }
  const patch = async (u: StaffUser, body: Partial<{ role: Role; active: boolean }>) => {
    setErr(null)
    try { await api(`/users/${u.id}`, { method: 'PATCH', body }); void load() } catch (ex) { setErr((ex as Error).message) }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Card title="الحسابات">
        <ErrorNote text={err} />
        <ul className="divide-y divide-slate-200">
          {users.map((u) => (
            <li key={u.id} className="py-3 flex flex-wrap items-center gap-3">
              <div className="flex-1 min-w-48">
                <p className="font-semibold">{u.display_name || '—'} {!u.active && <span className="text-xs text-red-800">(معطّل)</span>}</p>
                <p className="text-sm text-slate-600"><bdi dir="ltr">{u.email}</bdi> · آخر دخول: {fmtDate(u.last_login_at)}</p>
              </div>
              <select aria-label={`صلاحية ${u.email}`} value={u.role} disabled={u.id === me.id}
                onChange={(e) => void patch(u, { role: e.target.value as Role })} className={`${input} w-auto`}>
                {(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
              </select>
              <button type="button" className={btnGhost} disabled={u.id === me.id} onClick={() => void patch(u, { active: !u.active })}>
                {u.active ? 'تعطيل' : 'تفعيل'}
              </button>
            </li>
          ))}
        </ul>
      </Card>
      <Card title="حساب جديد">
        <form onSubmit={create} className="space-y-3">
          <label className="block text-sm font-semibold">البريد الإلكتروني للعمل
            <input type="email" required dir="ltr" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className={`${input} mt-1`} autoComplete="off" />
          </label>
          <label className="block text-sm font-semibold">الاسم الظاهر
            <input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} className={`${input} mt-1`} maxLength={100} />
          </label>
          <label className="block text-sm font-semibold">الصلاحية
            <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })} className={`${input} mt-1`}>
              {(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
            </select>
          </label>
          <label className="block text-sm font-semibold">كلمة مرور مؤقتة (10 أحرف على الأقل)
            <input type="password" required minLength={10} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} className={`${input} mt-1`} autoComplete="new-password" />
          </label>
          <button type="submit" className={btnPrimary}>إنشاء</button>
          {ok && <p role="status" className="text-sm text-teal-800">{ok}</p>}
        </form>
      </Card>
    </div>
  )
}
