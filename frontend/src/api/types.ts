// Mirrors backend/app/answer/schema.py (the Answer contract in CLAUDE.md).

export type Lang = 'ar' | 'en'
export type AnswerStatus =
  | 'answered' | 'clarify' | 'handoff' | 'out_of_scope' | 'confirm_transcript' | 'confirm_document'
export type ConditionResult = 'met' | 'not_met' | 'unknown' | 'needs_review'

export interface Condition { label: string; result: ConditionResult; explanation: string }
export interface Deadline { date: string | null; days_left: number | null; expired: boolean }
export interface Alternative { rule_id: string; title: string; why: string }
export interface Citation { title: string; article: string; url: string; effective_date: string }
export interface Estimate {
  bracket: string
  rate: string
  amount: number
  currency: 'EGP'
  notice: string
  citation: { title?: string; article?: string; url?: string; effective_date?: string }
}
export interface ClarifyingQuestion {
  text: string
  options: string[]
  fact: string | null
  values: (string | boolean)[]
}
export interface Extraction {
  method?: string
  pages?: number
  mean_confidence?: number | null
  masked_boxes?: number
  truncated?: boolean
  duration_s?: number | null
  warnings?: string[]
}

export interface LetterDate { raw: string; date: string; days_left: number | null; passed: boolean; context: string }
export interface Letter {
  kinds: string[]
  labels: string[]
  actions: string[]
  dates: LetterDate[]
  periods: string[]
  reliable: boolean
  notice: string
  account_specific: boolean
}

/** What the listen button reads (built on the server from this answer). */
export interface Speech {
  text: string
  lang: Lang
  /** server: POST /api/tts returns audio · browser: the device's own voice reads `text` */
  mode: 'server' | 'browser'
  token: string | null
}

export interface Answer {
  status: AnswerStatus
  language: Lang
  summary: string
  conditions: Condition[]
  documents: string[]
  steps: string[]
  deadline: Deadline
  alternatives: Alternative[]
  estimate: Estimate | null
  citations: Citation[]
  clarifying_question: ClarifyingQuestion | null
  suggested_questions: string[]
  redaction_notice: string | null
  handoff_id: string | null
  degraded_mode: boolean
  disclaimer: string
  session_id: string | null
  rule_ids: string[]
  intent: string | null
  offer_estimator: boolean
  extracted_text: string | null
  masked_preview: string | null
  extraction: Extraction | null
  letter: Letter | null
  speech?: Speech | null
}

export type InputSource = 'text' | 'voice' | 'document'
