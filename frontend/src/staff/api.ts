/** Staff console API client. The token lives in sessionStorage (cleared when the tab closes). */

export type Role = 'staff' | 'reviewer' | 'admin'
export type CaseStatus = 'new' | 'answered' | 'needs_specialist' | 'content_gap'
export type Result = 'met' | 'not_met' | 'unknown' | 'needs_review'

export interface StaffUser { id: number; email: string; display_name: string; role: Role; active: boolean; last_login_at: string | null }
export interface RuleCheck {
  rule_id: string; rule_version: number; title: string; is_sample: boolean; status: string; expired: boolean
  deadline: string | null; days_left: number | null
  conditions: { id: string; label: string; result: Result; is_exclusion: boolean }[]
  missing_facts: string[]
}
export interface Case {
  id: string; language: 'ar' | 'en'; reason: 'no_match' | 'needs_review' | 'user_request'; topics: string[]
  facts: Record<string, string | boolean>; rules_checked: RuleCheck[]; question_redacted: string | null
  redacted_types: string[]; summary: string; summary_source: 'llm' | 'template'; status: CaseStatus
  reply: string | null; staff_note: string | null; created_at: string; updated_at: string; replied_at: string | null
  updated_by: number | null
}
export interface CaseList { items: Case[]; counts: Record<CaseStatus, number>; total: number }
export interface StaffHit {
  chunk_id: number; source_id: string; title: string; article: string | null; url: string | null
  effective_date: string | null; published_date: string | null; text: string; numbers_reliable: boolean
  extraction: string; score: number; simplified: string | null
  related_rules: { rule_id: string; title_ar: string; title_en: string; is_sample: boolean }[]
}
export interface SearchOut { query_redacted: boolean; degraded: boolean; hits: StaffHit[] }
export interface FactOut { id: string; label: string; type: string; options: { value: string | boolean; label: string }[] }
export interface RuleInfo {
  rule_id: string; version: number; title: string; regime: string; topic: string | null; is_sample: boolean
  expired: boolean; facts: FactOut[]
  conditions: { id: string; label: string; facts: string[]; is_exclusion: boolean; needs_review: boolean }[]
}
export interface Evaluation {
  rule_id: string; rule_version: number; is_sample: boolean; title_ar: string; title_en: string
  status: 'likely_applies' | 'needs_info' | 'not_supported' | 'needs_review'; expired: boolean
  conditions: { id: string; label_ar: string; label_en: string | null; result: Result; missing_facts: string[]; is_exclusion: boolean }[]
  missing_facts: string[]
  deadline: { date: string | null; days_left: number | null; expired: boolean; approaching: boolean }
  alternatives: { rule_id: string; title_ar: string }[]
  citation: { title: string; article: string; url: string; effective_date: string }
}
export interface ReplyOut { text: string; rule_id: string; rule_version: number; status: string; citations: unknown[]; degraded: boolean; validator_fallback: boolean }
export interface Rating {
  id: number; user_id: number; kind: 'search' | 'template' | 'handoff'; rating: 'up' | 'down'; flagged: boolean
  rule_ids: string[]; handoff_id: string | null; query_redacted: string | null; answer_snapshot: string
  note: string | null; review_status: 'open' | 'resolved'; reviewer_note: string | null; reviewed_by: number | null
  reviewed_at: string | null; created_at: string
}

const TOKEN_KEY = 'tm-staff-token'
export const getToken = () => sessionStorage.getItem(TOKEN_KEY)
export const setToken = (t: string | null) => (t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY))

export class StaffError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

function message(status: number, body: unknown): string {
  const d = (body as { detail?: unknown })?.detail
  if (d && typeof d === 'object' && !Array.isArray(d) && 'message_ar' in d) return String((d as { message_ar: string }).message_ar)
  if (typeof d === 'string') {
    const known: Record<string, string> = {
      'insufficient role': 'صلاحياتك لا تسمح بهذا الإجراء.',
      'an account with this email exists': 'يوجد حساب بهذا البريد.',
      'invalid email': 'البريد غير صحيح.',
      'you cannot deactivate or demote your own account': 'لا يمكنك تعطيل حسابك أو تخفيض صلاحيته.',
      'too many attempts, try again in a minute': 'محاولات كثيرة، حاول بعد دقيقة.',
    }
    if (known[d]) return known[d]
    if (d.startsWith('password must be')) return 'كلمة المرور يجب ألا تقل عن 10 أحرف.'
  }
  if (status === 0) return 'تعذّر الاتصال بالخادم.'
  if (status === 422) return 'البيانات المدخلة غير صحيحة.'
  return 'حدث خطأ غير متوقع.'
}

export const onUnauthorized = new EventTarget()

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = {}
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  if (init.body !== undefined) headers['Content-Type'] = 'application/json'
  let res: Response
  try {
    res = await fetch(`/api/staff${path}`, { method: init.method ?? 'GET', headers,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined })
  } catch {
    throw new StaffError(0, message(0, null))
  }
  let body: unknown = null
  try { body = await res.json() } catch { /* empty body */ }
  if (res.status === 401 && path !== '/login') {
    setToken(null)
    onUnauthorized.dispatchEvent(new Event('logout'))
  }
  if (!res.ok) throw new StaffError(res.status, message(res.status, body))
  return body as T
}

export const login = (email: string, password: string) =>
  api<{ token: string; expires_at: string; user: StaffUser }>('/login', { method: 'POST', body: { email, password } })

export const roleAtLeast = (role: Role, min: Role) => {
  const order: Role[] = ['staff', 'reviewer', 'admin']
  return order.indexOf(role) >= order.indexOf(min)
}

export const STATUS_LABEL: Record<CaseStatus, string> = {
  new: 'جديدة', answered: 'تم الرد', needs_specialist: 'تحتاج متخصص', content_gap: 'فجوة محتوى',
}
export const REASON_LABEL: Record<Case['reason'], string> = {
  no_match: 'لا توجد إجابة موثوقة', needs_review: 'شرط يحتاج مراجعة', user_request: 'طلب من السائل',
}
export const RESULT_LABEL: Record<Result, string> = {
  met: 'مستوفى', not_met: 'غير مستوفى', unknown: 'غير معروف', needs_review: 'يحتاج مراجعة',
}
export const OVERALL_LABEL: Record<string, string> = {
  likely_applies: 'تبدو الشروط متحققة (غير ملزم)', needs_info: 'تنقصه معلومات',
  not_supported: 'لا تبدو الشروط متحققة', needs_review: 'يحتاج مراجعة موظف',
}
export const ROLE_LABEL: Record<Role, string> = { staff: 'موظف', reviewer: 'مراجع', admin: 'مسؤول' }

export const fmtDate = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('ar-EG-u-nu-latn', { dateStyle: 'medium', timeStyle: 'short' }) : '—'

// ---------------------------------------------------------------- dashboard (anonymized aggregates only)
export interface Bucket { key: string; count: number }
export interface Split { buckets: Bucket[]; hidden: number }
export interface DayRow {
  day: string; total: number; answered: number | null; clarify: number | null; handoff: number | null
  out_of_scope: number | null; synthetic: boolean
}
export interface QuestionGroup {
  label: string; label_source: 'llm' | 'keywords' | 'topic'; count: number; share_pct: number; topics: string[]
  intent: string; keywords: string[]; synthetic: boolean
}
export interface FrictionPoint {
  rule_id: string; rule_title: string; condition_id: string; condition_label: string; evaluated: number
  unknown: number; not_met: number; needs_review: number; friction_pct: number; synthetic: boolean
}
export interface Dashboard {
  window_days: number; since: string; min_group: number; synthetic_events: number; real_events: number
  kpis: { total_questions: number; answered_pct: number; clarify_pct: number; handoff_pct: number
    out_of_scope_pct: number; avg_latency_ms: number; estimator_uses: number }
  trend: DayRow[]; languages: Split; channels: Split
  top_questions: QuestionGroup[]; uncovered: QuestionGroup[]; friction: FrictionPoint[]
}
export interface Ops {
  window_days: number; requests: number; requests_per_day: Bucket[]; avg_tokens_per_answer: number
  cost_per_1000_questions_usd: number | null; unpriced_models: string[]; degraded_pct: number
  validator_fallback_pct: number; llm_error_pct: number; avg_latency_ms: number; p95_latency_ms: number
  estimator_uses: number; synthetic_events: number
  models: { model: string; calls: number; failed_calls: number; input_tokens: number; output_tokens: number; cost_usd: number | null }[]
}
export const LANGUAGE_LABEL: Record<string, string> = { ar: 'عربي', franco: 'فرانكو', en: 'إنجليزي' }
export const CHANNEL_LABEL: Record<string, string> = { text: 'نص', voice: 'صوت', document: 'مستند' }
export const LABEL_SOURCE: Record<QuestionGroup['label_source'], string> = {
  llm: 'صياغة عامة بالذكاء الاصطناعي', keywords: 'كلمات مشتركة', topic: 'نية + موضوع',
}
