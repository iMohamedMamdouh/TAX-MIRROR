import { useCallback, useEffect, useRef, useState } from 'react'

export const MAX_SECONDS = 120

type State = 'idle' | 'recording' | 'denied' | 'unsupported'

function pickMime(): string | undefined {
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']
  return candidates.find((m) => typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported?.(m))
}

/** MediaRecorder wrapper: start → stop(send) | cancel. Auto-stops at MAX_SECONDS. Audio stays in memory. */
export function useRecorder(onDone: (audio: Blob) => void) {
  const [state, setState] = useState<State>('idle')
  const [seconds, setSeconds] = useState(0)
  const rec = useRef<MediaRecorder | null>(null)
  const chunks = useRef<Blob[]>([])
  const keep = useRef(true)
  const timer = useRef<number | null>(null)
  const doneRef = useRef(onDone)
  useEffect(() => {
    doneRef.current = onDone
  }, [onDone])

  const cleanup = useCallback(() => {
    if (timer.current) window.clearInterval(timer.current)
    timer.current = null
    rec.current?.stream.getTracks().forEach((t) => t.stop())
    rec.current = null
  }, [])

  useEffect(() => cleanup, [cleanup])

  const start = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setState('unsupported')
      return
    }
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      setState('denied')
      return
    }
    const mime = pickMime()
    const r = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
    chunks.current = []
    keep.current = true
    r.ondataavailable = (e) => e.data.size && chunks.current.push(e.data)
    r.onstop = () => {
      const blob = new Blob(chunks.current, { type: r.mimeType || mime || 'audio/webm' })
      chunks.current = []
      cleanup()
      setState('idle')
      if (keep.current && blob.size > 0) doneRef.current(blob)
    }
    rec.current = r
    r.start()
    setSeconds(0)
    setState('recording')
    const began = Date.now()
    timer.current = window.setInterval(() => {
      const s = Math.floor((Date.now() - began) / 1000)
      setSeconds(s)
      if (s >= MAX_SECONDS && r.state !== 'inactive') r.stop()
    }, 250)
  }, [cleanup])

  const stop = useCallback(() => {
    keep.current = true
    if (rec.current && rec.current.state !== 'inactive') rec.current.stop()
  }, [])

  const cancel = useCallback(() => {
    keep.current = false
    if (rec.current && rec.current.state !== 'inactive') rec.current.stop()
  }, [])

  return { state, seconds, start, stop, cancel, reset: () => setState('idle') }
}
