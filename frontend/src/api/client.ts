import type { Answer, InputSource, Lang, Speech } from './types'

/** Error with a server-provided, user-safe message (never contains what the user sent). */
export class ApiError extends Error {
  status: number
  code: string
  messages: Partial<Record<Lang, string>>
  constructor(status: number, code: string, messages: Partial<Record<Lang, string>> = {}) {
    super(code)
    this.status = status
    this.code = code
    this.messages = messages
  }
}

async function parse(res: Response): Promise<Answer> {
  if (res.ok) return (await res.json()) as Answer
  let code = `http_${res.status}`
  let messages: Partial<Record<Lang, string>> = {}
  try {
    const body = await res.json()
    const d = body?.detail
    if (d && typeof d === 'object' && !Array.isArray(d)) {
      code = d.code ?? code
      messages = { ar: d.message_ar, en: d.message_en }
    }
  } catch {
    /* non-JSON error body */
  }
  throw new ApiError(res.status, code, messages)
}

async function post(url: string, init: RequestInit): Promise<Answer> {
  let res: Response
  try {
    res = await fetch(url, init)
  } catch {
    throw new ApiError(0, 'network')
  }
  return parse(res)
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export function ask(params: {
  sessionId: string | null
  text?: string
  answer?: { fact: string; value: string | boolean }
  inputSource?: InputSource
  lang?: Lang
}): Promise<Answer> {
  return post('/api/ask', json({
    session_id: params.sessionId,
    text: params.text ?? '',
    answer: params.answer ?? null,
    input_source: params.inputSource ?? 'text',
    lang: params.lang ?? null,
  }))
}

/** The exact turnover goes only to this endpoint; the server never stores or logs it. */
export function estimate(params: {
  sessionId: string | null
  annualTurnover: string
  lang: Lang
  facts?: Record<string, string | boolean>
}): Promise<Answer> {
  return post('/api/estimate', json({
    session_id: params.sessionId,
    annual_turnover: params.annualTurnover,
    lang: params.lang,
    facts: params.facts ?? {},
  }))
}

function upload(url: string, file: Blob, filename: string, sessionId: string | null, lang: Lang): Promise<Answer> {
  const form = new FormData()
  form.append('file', file, filename)
  if (sessionId) form.append('session_id', sessionId)
  form.append('lang', lang)
  return post(url, { method: 'POST', body: form })
}

export const sendVoice = (audio: Blob, sessionId: string | null, lang: Lang) => {
  const ext = audio.type.includes('ogg') ? 'ogg' : audio.type.includes('mp4') ? 'm4a' : 'webm'
  return upload('/api/ask/voice', audio, `voice.${ext}`, sessionId, lang)
}

export const sendDocument = (file: File, sessionId: string | null, lang: Lang) =>
  upload('/api/ask/document', file, file.name || 'document', sessionId, lang)

// ---------------------------------------------------------------- handoff (public)

export interface HandoffInfo {
  handoff_id: string
  status: 'new' | 'answered' | 'needs_specialist' | 'content_gap'
  reply: string | null
  replied_at: string | null
  created_at: string
}

async function parseJson<T>(res: Response): Promise<T> {
  if (res.ok) return (await res.json()) as T
  await parse(res) // throws ApiError with the server's safe message
  throw new ApiError(res.status, `http_${res.status}`)
}

/** Forward the conversation to a staff member. The question is shielded on the server like every text. */
export async function requestHandoff(sessionId: string, question: string | null, lang: Lang): Promise<HandoffInfo> {
  let res: Response
  try {
    res = await fetch('/api/handoff', json({ session_id: sessionId, question, lang }))
  } catch {
    throw new ApiError(0, 'network')
  }
  return parseJson<HandoffInfo>(res)
}

export async function readHandoff(id: string, sessionId: string): Promise<HandoffInfo> {
  let res: Response
  try {
    res = await fetch(`/api/handoff/${encodeURIComponent(id)}?session_id=${encodeURIComponent(sessionId)}`)
  } catch {
    throw new ApiError(0, 'network')
  }
  return parseJson<HandoffInfo>(res)
}

// ---------------------------------------------------------------- exports (rebuilt on the server from the engine)

/** Calendar file URL for a rule's deadline or a date read from a letter (no personal data in the file). */
export function deadlineIcsUrl(params: { ruleId?: string; date?: string; lang: Lang }): string {
  const q = new URLSearchParams({ lang: params.lang })
  if (params.ruleId) q.set('rule_id', params.ruleId)
  if (params.date) q.set('date', params.date)
  return `/api/export/deadline.ics?${q.toString()}`
}

/** Readiness report PDF: the server builds it from the rule and the session's categorical facts only. */
export async function downloadReport(ruleId: string, sessionId: string | null, lang: Lang): Promise<void> {
  let res: Response
  try {
    res = await fetch('/api/export/report', json({ rule_id: ruleId, session_id: sessionId, lang }))
  } catch {
    throw new ApiError(0, 'network')
  }
  if (!res.ok) await parse(res)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `tax-mirror-report-${ruleId}.pdf`
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

// ---------------------------------------------------------------- listen (text-to-speech)

/** Audio for a server-signed answer text. Throws ApiError (503 tts_unavailable → use the device voice). */
export async function fetchSpeech(speech: Speech): Promise<Blob> {
  let res: Response
  try {
    res = await fetch('/api/tts', json({ text: speech.text, lang: speech.lang, token: speech.token }))
  } catch {
    throw new ApiError(0, 'network')
  }
  if (!res.ok) await parse(res)
  return res.blob()
}
