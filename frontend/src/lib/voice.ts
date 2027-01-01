import { useEffect, useRef, useState } from 'react'
import { isNative, nativeAction } from './native'

export type VoiceState = 'idle' | 'requesting' | 'listening' | 'transcribing' | 'thinking' | 'speaking' | 'paused' | 'interrupted' | 'error'
type SpeechEvent = { results: ArrayLike<ArrayLike<{ transcript: string }>> }
type Recognition = {
  continuous: boolean; interimResults: boolean
  onstart: (() => void) | null; onresult: ((event: SpeechEvent) => void) | null
  onerror: ((event: { error: string }) => void) | null; onend: (() => void) | null
  start: () => void; stop: () => void; abort?: () => void
}
type SpeechWindow = Window & { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition }
const browserRecognition = () => (window as SpeechWindow).SpeechRecognition || (window as SpeechWindow).webkitSpeechRecognition

type NativeVoiceEvent = { id: string; kind: string; text?: string; message?: string; available?: boolean; microphone?: string; recognition?: string; voices?: {id:string; name:string}[] }
function nativeVoice(action: string, id: string, extra: Record<string, unknown> = {}) {
  nativeAction(`voice_engine:${JSON.stringify({action, id, ...extra})}`)
}

export function cleanSpokenText(text: string): string {
  return text.replace(/\x60\x60\x60[\s\S]*?\x60\x60\x60/g, ' Code example omitted. ')
    .replace(/\x60\x60\x60[\s\S]*$/g, ' Code example omitted. ')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/[^\s)>]+/gi, '')
    .replace(/\[(?:\d+(?:\s*[,–-]\s*\d+)*|source[^\]]*)\]/gi, '')
    .replace(/^\s*(?:#{1,6}\s+|[-*+]\s+|>\s*)/gm, '')
    .replace(/[*_~\x60]+/g, '')
    .replace(/\s+/g, ' ').trim()
}

export function speechSegments(text: string, limit = 420): string[] {
  const words = cleanSpokenText(text).split(/\s+/).filter(Boolean)
  const result: string[] = []
  let chunk = ''
  for (const word of words) {
    if (word.length > limit) {
      if (chunk) result.push(chunk)
      for (let i = 0; i < word.length; i += limit) result.push(word.slice(i, i + limit))
      chunk = ''; continue
    }
    if (chunk && chunk.length + word.length + 1 > limit) { result.push(chunk); chunk = '' }
    chunk += (chunk ? ' ' : '') + word
  }
  if (chunk) result.push(chunk)
  return result
}

function recognitionError(code: string) {
  if (['not-allowed', 'service-not-allowed'].includes(code)) return 'Microphone or speech permission was denied. Check browser and macOS permissions.'
  if (code === 'audio-capture') return 'No usable microphone was found.'
  if (code === 'no-speech') return 'No speech was detected. Try again.'
  if (code === 'network') return 'The browser speech service could not be reached.'
  return 'Speech recognition failed. Try again or type your message.'
}

export function useVoiceCapabilities(includeInput = true) {
  const native = isNative()
  const [status, setStatus] = useState<NativeVoiceEvent | null>(null)
  const [voices, setVoices] = useState<{id:string; name:string}[]>([])
  useEffect(() => {
    if (native && !includeInput) return
    if (native) {
      const id = crypto.randomUUID()
      const refresh = () => nativeVoice('status', id)
      function receive(event: Event) {
        const value = (event as CustomEvent<NativeVoiceEvent>).detail
        if (value.id === id && value.kind === 'status') { setStatus(value); setVoices(value.voices ?? []) }
        else if (['listening', 'finished', 'error'].includes(value.kind)) refresh()
      }
      window.addEventListener('cado-voice', receive)
      window.addEventListener('focus', refresh)
      refresh()
      return () => { window.removeEventListener('cado-voice', receive); window.removeEventListener('focus', refresh) }
    }
    function readVoices() { setVoices(window.speechSynthesis?.getVoices().map(v => ({id:v.name, name:v.name})) ?? []) }
    readVoices()
    window.speechSynthesis?.addEventListener?.('voiceschanged', readVoices)
    return () => window.speechSynthesis?.removeEventListener?.('voiceschanged', readVoices)
  }, [native, includeInput])
  return { native, status, voices, inputAvailable: native ? !status || status.available !== false || status.microphone === 'required' || status.recognition === 'required' : !!browserRecognition(),
    outputAvailable: native || ('speechSynthesis' in window && typeof SpeechSynthesisUtterance !== 'undefined') }
}

export function useVoiceEngine(options: {
  rate?: number; voiceName?: string; onTranscript?: (text:string) => void; onFinal?: (text:string) => void; onSpeechEnd?: () => void
}) {
  const [state, setState] = useState<VoiceState>('idle')
  const [error, setError] = useState('')
  const listener = useRef<{id:string; recognition?: Recognition; text:string; failed?: boolean} | null>(null)
  const player = useRef<{id:string; chunks:string[]; index:number} | null>(null)
  const owner = useRef(crypto.randomUUID())
  const latest = useRef(options)
  latest.current = options
  const consent = useRef(false)
  const browserTimer = useRef<number | null>(null)
  const speakingWatch = useRef<number | null>(null)
  function clearTimers() {
    if (browserTimer.current !== null) window.clearTimeout(browserTimer.current)
    if (speakingWatch.current !== null) window.clearTimeout(speakingWatch.current)
    browserTimer.current = speakingWatch.current = null
  }
  function cancel(update = true) {
    clearTimers()
    const input = listener.current; const output = player.current
    listener.current = null; player.current = null
    if (input) {
      if (isNative()) nativeVoice('cancel', input.id)
      else { try { if (input.recognition?.abort) input.recognition.abort(); else input.recognition?.stop() } catch { /* already stopped */ } }
    }
    if (output) {
      if (isNative()) nativeVoice('stop', output.id)
      else window.speechSynthesis?.cancel()
    }
    if (update) setState('interrupted')
  }
  function exclusive() { window.dispatchEvent(new CustomEvent('cado-voice-exclusive', {detail: owner.current})) }
  function fail(message: string) { cancel(false); setError(message); setState('error') }
  function finish(text: string) {
    clearTimers(); listener.current = null
    setState('idle')
    latest.current.onFinal?.(text.trim())
  }
  function stopListening() {
    const active = listener.current
    if (!active) return
    setState('transcribing')
    if (isNative()) nativeVoice('finish', active.id)
    else {
      try {
        active.recognition?.stop()
        if (listener.current?.id === active.id) {
          if (browserTimer.current !== null) window.clearTimeout(browserTimer.current)
          browserTimer.current = window.setTimeout(() => { if (listener.current?.id === active.id) { cancel(false); finish(active.text) } }, 5000)
        }
      } catch { finish(active.text) }
    }
  }
  function startListening(handsFree = false) {
    cancel(false); exclusive(); setError('')
    const id = crypto.randomUUID()
    if (isNative()) {
      listener.current = {id, text:''}; setState('requesting'); nativeVoice('start', id, {handsFree}); return
    }
    const Constructor = browserRecognition()
    if (!Constructor) { fail('Speech recognition is unavailable. Use the macOS app or system Dictation.'); return }
    if (!consent.current) {
      if (!window.confirm('Browser speech recognition may send microphone audio to the browser’s speech service. Allow this for this voice session?')) {
        setState('idle'); return
      }
      consent.current = true
    }
    const recognizer = new Constructor()
    const active = {id, recognition:recognizer, text:''}
    listener.current = active
    recognizer.continuous = false; recognizer.interimResults = true
    recognizer.onstart = () => { if (listener.current?.id === id) setState('listening') }
    recognizer.onresult = event => {
      if (listener.current?.id !== id) return
      active.text = Array.from(event.results).map(result => result[0]?.transcript ?? '').join(' ').trim()
      setState('listening'); latest.current.onTranscript?.(active.text)
    }
    recognizer.onerror = event => { if (listener.current?.id === id) fail(recognitionError(event.error)) }
    recognizer.onend = () => { if (listener.current?.id === id) finish(active.text) }
    try {
      setState('requesting'); recognizer.start()
      browserTimer.current = window.setTimeout(() => { if (listener.current?.id === id) stopListening() }, 45000)
    } catch { fail('Could not start the microphone. Check permissions.') }
  }
  function nextSegment(id: string) {
    const active = player.current
    if (!active || active.id !== id) return
    if (active.index >= active.chunks.length) {
      player.current = null; clearTimers(); setState('idle'); latest.current.onSpeechEnd?.(); return
    }
    if (speakingWatch.current !== null) window.clearTimeout(speakingWatch.current)
    const text = active.chunks[active.index++]
    speakingWatch.current = window.setTimeout(() => { if (player.current?.id === id) fail('Speech playback did not finish. Try again.') }, 120000)
    if (isNative()) {
      nativeVoice('speak', id, {text, rate:latest.current.rate ?? 1, voice:latest.current.voiceName ?? ''})
      return
    }
    const item = new SpeechSynthesisUtterance(text)
    item.rate = latest.current.rate ?? 1
    item.voice = window.speechSynthesis.getVoices().find(v => v.name === latest.current.voiceName) ?? null
    item.onstart = () => { if (player.current?.id === id) setState('speaking') }
    item.onend = () => { if (player.current?.id === id) nextSegment(id) }
    item.onerror = () => { if (player.current?.id === id) fail('Speech playback failed.') }
    window.speechSynthesis.speak(item)
  }
  function speak(text:string) {
    cancel(false); exclusive(); setError('')
    if (!isNative() && (!window.speechSynthesis || typeof SpeechSynthesisUtterance === 'undefined')) { fail('Speech output is unavailable.'); return }
    const chunks = speechSegments(text)
    if (!chunks.length) { setState('idle'); latest.current.onSpeechEnd?.(); return }
    const id = crypto.randomUUID()
    player.current = {id,chunks,index:0}; setState('requesting'); nextSegment(id)
  }
  function pauseResume() {
    const active = player.current
    if (!active) return
    if (isNative()) nativeVoice(state === 'paused' ? 'resume' : 'pause', active.id)
    else if (state === 'paused') { window.speechSynthesis.resume(); setState('speaking') }
    else { window.speechSynthesis.pause(); setState('paused') }
  }
  useEffect(() => {
    function event(e: Event) {
      const value = (e as CustomEvent<NativeVoiceEvent>).detail
      if (listener.current?.id === value.id) {
        if (value.kind === 'requesting' || value.kind === 'listening' || value.kind === 'transcribing') setState(value.kind)
        if (value.kind === 'transcript') { listener.current.text = value.text ?? ''; latest.current.onTranscript?.(listener.current.text) }
        if (value.kind === 'finished') finish(value.text ?? listener.current.text)
        if (value.kind === 'cancelled') { listener.current = null; setState('interrupted') }
        if (value.kind === 'error') fail(value.message ?? 'Voice input failed.')
      } else if (player.current?.id === value.id) {
        if (value.kind === 'speech_started') setState('speaking')
        if (value.kind === 'speech_paused') setState('paused')
        if (value.kind === 'speech_finished') nextSegment(value.id)
        if (value.kind === 'speech_cancelled') { player.current = null; setState('interrupted') }
      }
    }
    function other(e: Event) { if ((e as CustomEvent<string>).detail !== owner.current && (listener.current || player.current)) cancel() }
    function emergency() { cancel() }
    window.addEventListener('cado-voice', event)
    window.addEventListener('cado-voice-exclusive', other)
    window.addEventListener('cado-emergency-stop', emergency)
    window.addEventListener('pagehide', emergency)
    return () => {
      window.removeEventListener('cado-voice', event)
      window.removeEventListener('cado-voice-exclusive', other)
      window.removeEventListener('cado-emergency-stop', emergency)
      window.removeEventListener('pagehide', emergency)
      cancel(false)
    }
  }, [])
  return { state, error, startListening, stopListening, cancel, speak, pauseResume, listening: !!listener.current, speaking: !!player.current }
}
