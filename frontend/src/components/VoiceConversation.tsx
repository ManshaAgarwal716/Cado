import { useEffect, useRef, useState } from 'react'
import { Mic, MicOff, VolumeX, X, Send, Pause, Play } from 'lucide-react'
import Mascot from './Mascot'
import { useVoiceCapabilities, useVoiceEngine, type VoiceState } from '../lib/voice'

const labels: Record<VoiceState, string> = {
  idle:'Ready when you are', requesting:'Starting voice…', listening:'Listening', transcribing:'Transcribing',
  thinking:'Cado is responding', speaking:'Speaking', paused:'Speech paused', interrupted:'Interrupted', error:'Voice needs attention',
}

export default function VoiceConversation({ onSend, onExit, onAbort, inputEnabled = true, outputEnabled = true,
  defaultHandsFree = false, rate = 1, voiceName = '' }: {
  onSend: (text:string, work:boolean) => Promise<string | undefined>; onExit: () => void; onAbort: () => void
  inputEnabled?: boolean; outputEnabled?: boolean; defaultHandsFree?: boolean; rate?:number; voiceName?:string
}) {
  const [handsFree, setHandsFree] = useState(defaultHandsFree)
  const [work, setWork] = useState(false)
  const [draft, setDraft] = useState('')
  const [reply, setReply] = useState('')
  const [thinking, setThinking] = useState(false)
  const [error, setError] = useState('')
  const closeButton = useRef<HTMLButtonElement>(null)
  const active = useRef(true)
  const running = useRef(false)
  const turn = useRef(0)
  const loop = useRef(false)
  const capabilities = useVoiceCapabilities()
  const voice = useVoiceEngine({
    rate, voiceName,
    onTranscript: setDraft,
    onFinal: text => {
      const command = text.trim().toLowerCase().replace(/[.!?]+$/, '')
      if (['exit voice mode','close voice','exit voice','cancel voice'].includes(command)) { exit(); return }
      if (['stop listening','stop speaking','stop voice'].includes(command)) { interrupt(); return }
      setDraft(text)
      if (handsFree && loop.current && text.trim()) void send(text)
      else if (!text.trim()) { loop.current = false; setError('No speech was recognized. Try again.') }
    },
    onSpeechEnd: () => { if (active.current && loop.current && handsFree && inputEnabled) voice.startListening(true) },
  })
  const state: VoiceState = thinking ? 'thinking' : voice.state
  useEffect(() => {
    active.current = true
    closeButton.current?.focus()
    function stopAll() { loop.current = false; if (running.current) { turn.current++; running.current = false; setThinking(false); onAbort() } }
    window.addEventListener('cado-emergency-stop', stopAll)
    return () => { active.current = false; loop.current = false; if (running.current) onAbort(); window.removeEventListener('cado-emergency-stop', stopAll) }
  }, [])
  useEffect(() => {
    if (voice.state === 'error' || voice.state === 'interrupted') loop.current = false
  }, [voice.state])
  useEffect(() => {
    if ((!inputEnabled && voice.listening) || (!outputEnabled && voice.speaking)) interrupt()
  }, [inputEnabled, outputEnabled])
  function listen() {
    if (!inputEnabled || !capabilities.inputAvailable || thinking) return
    setError(''); setDraft(''); loop.current = handsFree
    voice.startListening(handsFree)
  }
  async function send(text = draft) {
    if (!text.trim() || running.current) return
    const question = text.trim()
    const turnId = ++turn.current
    voice.cancel(false)
    running.current = true; setThinking(true); setError(''); setDraft(''); setReply('')
    try {
      const answer = await onSend(question, work)
      if (!active.current || turn.current !== turnId) return
      if (!answer) { loop.current = false; setDraft(question); setError('The request did not return a response. Check Cado’s status or try again.'); return }
      setReply(answer)
      if (outputEnabled) voice.speak(answer)
      else if (loop.current && handsFree && inputEnabled) voice.startListening(true)
    } catch (cause) {
      loop.current = false
      if (active.current && turn.current === turnId) { setDraft(question); setError(cause instanceof Error ? cause.message : 'Could not complete the voice request.') }
    } finally { if (turn.current === turnId) { running.current = false; if (active.current) setThinking(false) } }
  }
  function interrupt() {
    loop.current = false
    voice.cancel()
    if (running.current) { turn.current++; running.current = false; onAbort(); setThinking(false) }
  }
  function exit() { interrupt(); active.current = false; onExit() }
  return <div className="voice-overlay"><section className={`voice-conversation voice-state-${state}`} role="dialog" aria-modal="true" aria-label="Voice conversation" onKeyDown={event => { if (event.key === 'Escape') exit() }}>
    <header><div><strong>Talk with Cado</strong><small>{capabilities.native ? 'On-device speech recognition' : 'Browser speech recognition'}</small></div><button ref={closeButton} aria-label="Exit voice mode" onClick={exit}><X size={22}/></button></header>
    <div className="voice-orb"><Mascot size="large"/></div>
    <div className="voice-state-label" role="status">{labels[state]}</div>
    <div className="voice-choice"><label><input type="checkbox" checked={handsFree} onChange={event => { interrupt(); setHandsFree(event.target.checked) }}/> Hands-free conversation</label><label><input type="checkbox" checked={work} onChange={event => setWork(event.target.checked)}/> Run a goal</label></div>
    {!inputEnabled ? <p>Voice input is disabled in Settings.</p> : !capabilities.inputAvailable ? <p>Speech recognition is unavailable. Use macOS Dictation or type below.</p> : <p>{handsFree ? 'Press the microphone to begin. Recognized speech sends automatically until you stop.' : 'Press the microphone, speak, then review and send your words.'}</p>}
    {!outputEnabled && <p>Voice output is disabled. Replies appear as text.</p>}
    <label className="voice-preview">Your message<textarea aria-label="Voice transcript" value={draft} onChange={event => setDraft(event.target.value)} placeholder="Your words appear here…" rows={3}/></label>
    <div className="voice-actions">
      <button className="voice-mic" disabled={!inputEnabled || !capabilities.inputAvailable || thinking} onClick={() => voice.listening ? voice.stopListening() : listen()} aria-label={voice.listening ? 'Finish recording' : 'Start listening'}>{voice.listening ? <MicOff/> : <Mic/>}</button>
      <button disabled={thinking || voice.listening || !draft.trim()} onClick={() => void send()} aria-label="Send voice message"><Send/> Send</button>
      {voice.speaking && <button onClick={voice.pauseResume} aria-label={state === 'paused' ? 'Resume speech' : 'Pause speech'}>{state === 'paused' ? <Play size={19}/> : <Pause size={19}/>}</button>}
      {(voice.listening || voice.speaking || thinking || loop.current) && <button onClick={interrupt} aria-label="Interrupt Cado"><VolumeX/> Stop</button>}
    </div>
    {(voice.error || error) && <p role="alert">{voice.error || error}</p>}
    {reply && <div className="voice-reply" aria-live="polite">{reply}</div>}
    <small>Microphone audio is not saved by Cado. {capabilities.native ? 'Native recognition stays on your Mac.' : 'Browser recognition may use its speech service with your consent.'}</small>
  </section></div>
}
