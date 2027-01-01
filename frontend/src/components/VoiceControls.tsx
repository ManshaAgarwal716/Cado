import { useEffect, useRef } from 'react'
import { Mic, MicOff, Volume2, VolumeX, Pause, Play } from 'lucide-react'
import { useVoiceCapabilities, useVoiceEngine } from '../lib/voice'

export default function VoiceControls({ response, onTranscript, busy, rate = 1, voiceName = '', autoSpeak = false,
  inputEnabled = true, outputEnabled = true, outputOnly = false, showOutput = true, onVoiceMode }: {
  response: string; onTranscript: (text: string) => void; busy: boolean; rate?: number; voiceName?: string; autoSpeak?: boolean
  inputEnabled?: boolean; outputEnabled?: boolean; outputOnly?: boolean; showOutput?: boolean; onVoiceMode?: () => void
}) {
  const capability = useVoiceCapabilities(!outputOnly)
  const voice = useVoiceEngine({rate, voiceName, onTranscript})
  const lastSpoken = useRef('')
  useEffect(() => {
    if (!busy && response && response !== lastSpoken.current) {
      lastSpoken.current = response
      if (autoSpeak && outputEnabled) voice.speak(response)
    }
  }, [autoSpeak, busy, response, outputEnabled])
  useEffect(() => { if ((!inputEnabled && voice.listening) || (!outputEnabled && voice.speaking)) voice.cancel() }, [inputEnabled, outputEnabled])
  return <div className="voice-controls">
    {!outputOnly && <><button type="button" onClick={() => voice.listening ? voice.stopListening() : voice.startListening()} disabled={!inputEnabled || !capability.inputAvailable || busy}
      aria-label={voice.listening ? 'Stop listening' : 'Start voice input'} title={!inputEnabled ? 'Voice input disabled' : !capability.inputAvailable ? 'Speech recognition unavailable' : 'Start microphone input and review the transcript.'}>{voice.listening ? <MicOff size={18}/> : <Mic size={18}/>}</button>
      {voice.listening && <button type="button" onClick={() => voice.cancel()} aria-label="Cancel recording">×</button>}
      {onVoiceMode && <button type="button" className="voice-mode-button" aria-label="Open voice conversation" onClick={onVoiceMode}>Voice</button>}
      {!inputEnabled && <span className="voice-live">Voice input disabled</span>}
      {inputEnabled && !capability.inputAvailable && <span className="voice-live">Voice input unavailable</span>}
    </>}
    {(showOutput || voice.speaking) && capability.outputAvailable && outputEnabled && response && <>
      <button type="button" onClick={() => voice.speaking ? voice.cancel() : voice.speak(response)} aria-label={voice.speaking ? 'Stop speaking' : 'Speak Cado response'}>{voice.speaking ? <VolumeX size={18}/> : <Volume2 size={18}/>}</button>
      {voice.speaking && <button type="button" onClick={voice.pauseResume} aria-label={voice.state === 'paused' ? 'Resume speech' : 'Pause speech'}>{voice.state === 'paused' ? <Play size={17}/> : <Pause size={17}/>}</button>}
    </>}
    {voice.state === 'listening' && <span className="voice-live">● Listening · edit before sending</span>}
    {voice.state === 'requesting' && <span className="voice-live">Starting voice…</span>}
    {voice.state === 'transcribing' && <span className="voice-live">Transcribing…</span>}
    {voice.state === 'speaking' && <span className="voice-live">Speaking</span>}
    {voice.state === 'paused' && <span className="voice-live">Paused</span>}
    {voice.error && <span role="alert" className="voice-error">{voice.error}</span>}
  </div>
}
