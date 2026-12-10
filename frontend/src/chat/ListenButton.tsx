import { useEffect, useRef, useState } from 'react'
import { fetchSpeech } from '../api/client'
import type { Speech } from '../api/types'
import { strings } from '../i18n/strings'
import { SpeakerIcon, StopIcon } from './Icons'

/**
 * «استمع»: reads the answer's summary and steps (text built and signed on the server).
 * - mode "server": audio from POST /api/tts, cached per answer for the page's lifetime;
 *   if the server voice is unavailable, the device's own voice reads the same text.
 * - mode "browser": the device's voice (Web Speech API); the text never leaves the device.
 * One reading at a time on the page. A native <button> (keyboard: Tab, Enter/Space; Esc stops);
 * progress is announced to screen readers through a polite live region.
 */

type State = 'idle' | 'loading' | 'playing'

const audioUrls = new Map<string, string>() // token → object URL: each answer's audio is fetched once
let stopActive: (() => void) | null = null

const synth = (): SpeechSynthesis | null =>
  typeof window !== 'undefined' && 'speechSynthesis' in window ? window.speechSynthesis : null

/** Short pieces: some browsers stop long utterances after ~15 s. */
function pieces(text: string, max = 180): string[] {
  const parts = text.split(/(?<=[.!?؟:\n])\s+/).map((p) => p.trim()).filter(Boolean)
  const out: string[] = []
  for (const p of parts) {
    if (out.length && (out[out.length - 1] + ' ' + p).length <= max) out[out.length - 1] += ' ' + p
    else out.push(p)
  }
  return out
}

async function voiceFor(lang: string): Promise<SpeechSynthesisVoice | null | undefined> {
  const s = synth()
  if (!s) return undefined
  let voices = s.getVoices()
  if (!voices.length) {
    await new Promise<void>((resolve) => {
      const t = setTimeout(resolve, 1500)
      s.addEventListener('voiceschanged', () => { clearTimeout(t); resolve() }, { once: true })
    })
    voices = s.getVoices()
  }
  if (!voices.length) return null // list unknown (some mobiles): let the browser pick by `lang`
  const exact = voices.find((v) => v.lang.toLowerCase().startsWith(lang === 'ar' ? 'ar-eg' : 'en-us'))
  return exact ?? voices.find((v) => v.lang.toLowerCase().startsWith(lang)) ?? undefined
}

export function ListenButton({ speech }: { speech: Speech }) {
  const s = strings[speech.lang]
  const [state, setState] = useState<State>('idle')
  const [status, setStatus] = useState('')
  const [error, setError] = useState<string | null>(null)
  const stopRef = useRef<(() => void) | null>(null) // stops this button's audio / voice
  const externalRef = useRef<(() => void) | null>(null) // what another button calls to stop this one

  useEffect(() => () => {
    stopRef.current?.()
    if (stopActive === externalRef.current) stopActive = null
  }, [])

  const unsupported = speech.mode === 'browser' && !synth()
  if (unsupported) return null

  const done = (message: string, err: string | null = null) => {
    if (stopActive === externalRef.current) stopActive = null
    stopRef.current = null
    setState('idle')
    setStatus(message)
    setError(err)
  }

  const playUrl = (url: string, isCurrent: () => boolean) =>
    new Promise<void>((resolve, reject) => {
      const audio = new Audio(url)
      const prev = stopRef.current
      stopRef.current = () => { prev?.(); audio.pause(); audio.currentTime = 0 }
      audio.onended = () => resolve()
      audio.onerror = () => reject(new Error('audio'))
      audio.play().then(() => { if (isCurrent()) { setState('playing'); setStatus(s.listenPlaying) } }, reject)
    })

  const playDevice = async (isCurrent: () => boolean) => {
    const engine = synth()
    const voice = await voiceFor(speech.lang)
    if (!engine || voice === undefined) throw new Error('unavailable')
    if (!isCurrent()) return
    const prev = stopRef.current
    stopRef.current = () => { prev?.(); engine.cancel() }
    engine.cancel()
    const list = pieces(speech.text)
    await new Promise<void>((resolve, reject) => {
      list.forEach((piece, i) => {
        const u = new SpeechSynthesisUtterance(piece)
        u.lang = speech.lang === 'ar' ? 'ar-EG' : 'en-US'
        if (voice) u.voice = voice
        if (i === 0) u.onstart = () => { if (isCurrent()) { setState('playing'); setStatus(s.listenPlaying) } }
        if (i === list.length - 1) u.onend = () => resolve()
        u.onerror = (e) => (e.error === 'interrupted' || e.error === 'canceled' ? resolve() : reject(new Error(e.error)))
        engine.speak(u)
      })
    })
  }

  const start = async () => {
    stopActive?.() // one reading at a time on the page
    let current = true
    stopRef.current = () => { current = false }
    externalRef.current = () => { stopRef.current?.(); done('') }
    stopActive = externalRef.current
    const isCurrent = () => current
    setError(null)
    setState('loading')
    setStatus(s.listenLoading)
    try {
      let played = false
      if (speech.mode === 'server' && speech.token) {
        try {
          let url = audioUrls.get(speech.token)
          if (!url) {
            url = URL.createObjectURL(await fetchSpeech(speech))
            audioUrls.set(speech.token, url)
          }
          if (!isCurrent()) return
          await playUrl(url, isCurrent)
          played = true
        } catch {
          if (!isCurrent()) return
          // server voice unavailable or blocked → the device reads the same text
        }
      }
      if (!played) await playDevice(isCurrent)
      if (isCurrent()) done('')
    } catch (e) {
      if (isCurrent()) done('', e instanceof Error && e.message === 'unavailable' ? s.listenUnavailable : s.listenFailed)
    }
  }

  const stop = () => {
    stopRef.current?.()
    done(s.listenStopped)
  }

  const active = state !== 'idle'
  return (
    <div className="inline-flex flex-col gap-1">
      <button type="button" onClick={active ? stop : start}
        onKeyDown={(e) => { if (e.key === 'Escape' && active) { e.preventDefault(); stop() } }}
        aria-label={active ? s.listenStop : s.listenLabel} aria-busy={state === 'loading'}
        data-testid="listen" data-state={state}
        className={`inline-flex min-h-11 items-center gap-2 self-start rounded-xl border-2 px-3 py-2 text-sm font-semibold focus-visible:outline-3 focus-visible:outline-offset-2 focus-visible:outline-teal ${
          active ? 'border-teal bg-teal/10 text-teal-800' : 'border-navy/20 text-navy hover:bg-navy/5'}`}>
        {active
          ? <StopIcon className={`size-4 ${state === 'loading' ? 'motion-safe:animate-pulse' : ''}`} />
          : <SpeakerIcon className="size-4" />}
        <span>{active ? s.listenStop : s.listen}</span>
      </button>
      <span className="sr-only" role="status" aria-live="polite">{status}</span>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </div>
  )
}
