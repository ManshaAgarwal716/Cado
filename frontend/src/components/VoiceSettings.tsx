import { useState } from 'react'
import type { AppSettings } from '../lib/api'
import { useVoiceCapabilities } from '../lib/voice'
import VoiceControls from './VoiceControls'

export default function VoiceSettings({ settings, update }: {
  settings: AppSettings; update: <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => void
}) {
  const capability = useVoiceCapabilities()
  const [transcript, setTranscript] = useState('')
  return <section className="setting-card"><h2>Voice</h2>
    <label><input type="checkbox" checked={settings.voice_input_enabled !== false} onChange={e => update('voice_input_enabled', e.target.checked)}/> Enable voice input</label>
    <label><input type="checkbox" checked={settings.voice_output_enabled !== false} onChange={e => update('voice_output_enabled', e.target.checked)}/> Enable voice output</label>
    <label><input type="checkbox" checked={settings.voice_auto_speak} disabled={settings.voice_output_enabled === false} onChange={e => update('voice_auto_speak', e.target.checked)}/> Speak chat replies automatically</label>
    <label><input type="checkbox" checked={settings.voice_hands_free ?? false} onChange={e => update('voice_hands_free', e.target.checked)}/> Prefer hands-free conversation (starts only when you press the microphone)</label>
    <label>Speech speed <input type="range" min="0.6" max="1.5" step="0.1" value={settings.voice_rate} onChange={e => update('voice_rate', Number(e.target.value))}/>{settings.voice_rate.toFixed(1)}×</label>
    <label>Voice<select value={settings.voice_name} onChange={e => update('voice_name', e.target.value)}><option value="">System default</option>{capability.voices.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
    <p>{capability.native ? 'Native on-device speech recognition and macOS voice synthesis.' : 'Browser speech recognition and system speech output.'}</p>
    <p role="status">{capability.native && !capability.status ? 'Checking speech capability…' : capability.inputAvailable ? 'Speech input available.' : 'Speech input unavailable for this environment.'} {capability.status && `Microphone: ${capability.status.microphone}. Speech permission: ${capability.status.recognition}.`}</p>
    <p>{capability.outputAvailable ? 'Speech output available.' : 'Speech output unavailable.'}</p>
    <div className="voice-test"><strong>Test microphone and voice</strong><VoiceControls response="Hello! I'm Cado. Your voice output is ready." onTranscript={setTranscript} busy={false} rate={settings.voice_rate} voiceName={settings.voice_name} inputEnabled={settings.voice_input_enabled !== false} outputEnabled={settings.voice_output_enabled !== false}/><textarea aria-label="Microphone test transcript" value={transcript} onChange={e => setTranscript(e.target.value)} placeholder="Microphone test transcript" rows={2}/></div>
    <small>Microphone recording starts only after explicit activation. Native speech recognition stays on-device. Browser recognition may use an external speech service with your consent.</small>
  </section>
}
