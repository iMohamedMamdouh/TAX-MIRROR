import { useRef, useState } from 'react'
import { strings, type Lang } from '../i18n/strings'
import { MAX_SECONDS, useRecorder } from '../lib/recorder'
import { CameraIcon, ClipIcon, MicIcon, SendIcon, StopIcon, XIcon } from './Icons'

interface Props {
  uiLang: Lang
  busy: boolean
  onText: (text: string) => void
  onVoice: (audio: Blob) => void
  onFile: (file: File) => void
}

const iconBtn =
  'inline-flex items-center justify-center size-12 shrink-0 rounded-xl text-navy-700 hover:bg-slate-100 disabled:opacity-40'

export function InputBar({ uiLang, busy, onText, onVoice, onFile }: Props) {
  const s = strings[uiLang]
  const [text, setText] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const camRef = useRef<HTMLInputElement>(null)
  const rec = useRecorder(onVoice)
  const recording = rec.state === 'recording'

  const send = () => {
    const t = text.trim()
    if (!t || busy) return
    onText(t)
    setText('')
  }

  const pick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = '' // allow picking the same file again; nothing is kept here
    if (f) onFile(f)
  }

  const mm = String(Math.floor(rec.seconds / 60)).padStart(1, '0')
  const ss = String(rec.seconds % 60).padStart(2, '0')

  return (
    <div className="space-y-2">
      {(rec.state === 'denied' || rec.state === 'unsupported') && (
        <p role="alert" className="flex items-center justify-between gap-2 rounded-lg bg-amber-50 text-amber-900 px-3 py-2 text-sm">
          <span>{rec.state === 'denied' ? s.micDenied : s.micUnsupported}</span>
          <button type="button" onClick={rec.reset} aria-label={s.confirmCancel} className="p-1"><XIcon className="size-4" /></button>
        </p>
      )}
      {recording ? (
        <div className="flex items-center gap-3 rounded-2xl bg-white ring-2 ring-red-500/60 p-2 shadow-sm" role="status">
          <span className="relative ms-2 flex size-3" aria-hidden="true">
            <span className="absolute inline-flex size-full animate-ping rounded-full bg-red-500 opacity-75" />
            <span className="relative inline-flex size-3 rounded-full bg-red-600" />
          </span>
          <span className="flex-1 font-semibold">
            {s.recording} <bdi className="tabular-nums">{mm}:{ss}</bdi>
            <span className="text-slate-500 text-sm"> / {MAX_SECONDS / 60}:00</span>
          </span>
          <button type="button" onClick={rec.cancel} className={iconBtn} aria-label={s.cancelRecording}>
            <XIcon />
          </button>
          <button type="button" onClick={rec.stop} aria-label={s.stopRecording}
            className="inline-flex items-center gap-2 min-h-12 rounded-xl bg-red-600 px-4 font-semibold text-white hover:bg-red-700">
            <StopIcon className="size-4" /> {s.stopRecording}
          </button>
        </div>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); send() }}
          className="flex items-end gap-1 rounded-2xl bg-white ring-1 ring-slate-300 focus-within:ring-2 focus-within:ring-teal p-1.5 shadow-sm">
          <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp,application/pdf" hidden onChange={pick} />
          <input ref={camRef} type="file" accept="image/*" capture="environment" hidden onChange={pick} />
          <button type="button" className={iconBtn} disabled={busy} onClick={() => fileRef.current?.click()}
            aria-label={s.attach} title={s.attach}>
            <ClipIcon />
          </button>
          <button type="button" className={`${iconBtn} sm:hidden`} disabled={busy} onClick={() => camRef.current?.click()}
            aria-label={s.camera} title={s.camera}>
            <CameraIcon />
          </button>
          <label htmlFor="question" className="sr-only">{s.inputLabel}</label>
          <textarea id="question" value={text} rows={1} dir="auto" maxLength={2000}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                send()
              }
            }}
            placeholder={s.placeholder}
            className="flex-1 min-w-0 resize-none bg-transparent px-2 py-3 max-h-40 leading-relaxed outline-none field-sizing-content" />
          {text.trim() ? (
            <button type="submit" disabled={busy} aria-label={s.send}
              className="inline-flex items-center justify-center size-12 shrink-0 rounded-xl bg-navy text-white hover:bg-navy-700 disabled:opacity-50">
              <SendIcon className="size-5 rtl:-scale-x-100" />
            </button>
          ) : (
            <button type="button" disabled={busy} onClick={rec.start} aria-label={s.record} title={s.record}
              className="inline-flex items-center justify-center size-12 shrink-0 rounded-xl bg-teal-700 text-white hover:bg-teal-800 disabled:opacity-50">
              <MicIcon />
            </button>
          )}
        </form>
      )}
    </div>
  )
}
