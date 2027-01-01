import { useState } from 'react'
import { type WorkingProfile, resetProfile, saveProfile } from '../lib/api'

export const blankProfile: WorkingProfile = { name: '', goals: '', work: '', skills: '', communication: 'balanced', working_hours: '', priorities: '', tools: '', boundaries: '', expectations: '', autonomy: 'review', use_context: false, onboarded: false }

type Props = { profile: WorkingProfile; onChange: (profile: WorkingProfile) => void; compact?: boolean }
export function ProfileFields({ profile, onChange, compact }: Props) {
  function update<K extends keyof WorkingProfile>(key: K, value: WorkingProfile[K]) { onChange({ ...profile, [key]: value }) }
  const details = [ ['goals', 'Goals and what you want help with', 'Build projects, study, research opportunities…', 800], ['work', 'Current work, studies or projects', 'What are you working on?', 800], ['skills', 'Skills and experience', 'Your technical comfort level', 300], ['working_hours', 'Typical working hours', 'When do you prefer to work?', 160], ['priorities', 'Typical priorities', 'What matters most right now?', 400], ['tools', 'Tools and workspaces you use', 'Python, VS Code, project folders…', 400], ['boundaries', 'Personal boundaries', 'Things to avoid or ask about', 400], ['expectations', 'What a finished result looks like', 'Tests, documentation, source links…', 400] ] as const
  return <div className="profile-fields"><label>Preferred name<input value={profile.name} maxLength={80} onChange={e => update('name', e.target.value)} placeholder="Optional" /></label>{details.slice(0, compact ? 2 : details.length).map(([key, label, placeholder, max]) => <label key={key}>{label}<textarea value={profile[key]} maxLength={max} rows={2} placeholder={placeholder} onChange={e => update(key, e.target.value)} /></label>)}<label>Communication style<select value={profile.communication} onChange={e => update('communication', e.target.value as WorkingProfile['communication'])}><option value="balanced">Balanced and friendly</option><option value="concise">Concise and direct</option><option value="detailed">Detailed, step by step</option></select></label><label>Default project task permission<select value={profile.autonomy} onChange={e => update('autonomy', e.target.value as WorkingProfile['autonomy'])}><option value="review">Review edits and checks</option><option value="workspace">Allow workspace edits; review checks</option><option value="trusted">Allow workspace edits and trusted checks</option></select><small>Each task displays its scope. Consequential actions still require approval.</small></label><label className="toggle-row"><span>Use relevant profile details in AI requests<small>Selected details may be sent to the AI engine. Leave off to keep this profile local.</small></span><input type="checkbox" checked={profile.use_context} onChange={e => update('use_context', e.target.checked)} /></label></div>
}

export default function ProfileForm({ profile, onSaved }: { profile: WorkingProfile; onSaved: (profile: WorkingProfile) => void }) {
  const [draft, setDraft] = useState(profile)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  async function save(reset = false) {
    if (reset && !window.confirm('Clear your working profile? Saved memories, tasks and conversations will remain.')) return
    setBusy(true); setStatus('')
    try { const next = reset ? await resetProfile() : await saveProfile(draft); setDraft(next); onSaved(next); setStatus(reset ? 'Profile reset.' : 'Profile saved locally.') }
    catch (error) { setStatus(error instanceof Error ? error.message : 'Could not save your profile.') }
    finally { setBusy(false) }
  }
  return <section className="setting-card"><h2>Your working profile</h2><p>Everything is optional. Keep credentials and sensitive account details out of your profile.</p><ProfileFields profile={draft} onChange={setDraft}/><div className="setting-actions"><button className="primary-button" disabled={busy} onClick={() => void save()}>Save profile</button><button className="secondary-button danger-text" disabled={busy} onClick={() => void save(true)}>Reset profile</button></div><p role="status">{status}</p></section>
}
