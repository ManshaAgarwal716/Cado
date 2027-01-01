import { neutralAIText } from '../lib/api'
import { useEffect, useState } from 'react'
import { isNative, nativeAction } from '../lib/native'
import VoiceControls from './VoiceControls'
import Mascot from './Mascot'
import { goalKind, needsPersonalFolder, personalDelivery, personalLocation, photoBoothSource } from '../lib/goalRouting'
import MacControlPanel from './MacControlPanel'
import { detectMacGoal, type MacIntent } from '../lib/macGoals'
import ScreenshotOrganizer, { screenshotDestination } from './ScreenshotOrganizer'
import { createTask, getOverview, getSettings, taskAction, type AppSettings, type AgentTask, type LocalLocation, type Overview, type ProjectDelivery } from '../lib/api'

function tell(action: string) {
  if (isNative()) { nativeAction(action); return }
  const params = new URLSearchParams()
  if (action === 'tasks') params.set('tasks', '1')
  if (action === 'voice') params.set('voice', '1')
  if (action.startsWith('prompt:')) params.set('prompt', action.slice(7))
  if (action.startsWith('task:')) params.set('task', action.slice(5))
  window.location.href = `/?${params.toString()}`
}
export default function Companion() {
  const [preferences, setPreferences] = useState<AppSettings | null>(null)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [prompt, setPrompt] = useState('')
  const [mode, setMode] = useState<AgentTask['kind'] | 'auto' | 'chat'>('auto')
  const [optionsOpen, setOptionsOpen] = useState(false)
  const [projectId, setProjectId] = useState('')
  const [location, setLocation] = useState<LocalLocation | ''>('')
  const [delivery, setDelivery] = useState<ProjectDelivery>('changes')
  const [permission, setPermission] = useState<LocalLocation | null>(null)
  const [macIntent, setMacIntent] = useState<MacIntent | null>(null)
  const [organize, setOrganize] = useState<string | null>(null)
  const [submitted, setSubmitted] = useState<AgentTask | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    void getSettings().then(setPreferences).catch(() => {})
    const refresh = () => void getOverview().then(value => {
      setOverview(value)
      setError(previous => previous === 'Backend unavailable' ? '' : previous)
    }).catch(() => setError('Backend unavailable'))
    refresh()
    const timer = window.setInterval(refresh, 4000)
    return () => window.clearInterval(timer)
  }, [])
  const active = overview?.active_agent_tasks ?? []
  const latest = submitted && (active.find(task => task.id === submitted.id) ?? overview?.recent_agent_tasks?.find(task => task.id === submitted.id) ?? submitted)
  const first = latest ?? active.find(task => ['awaiting_approval','awaiting_input'].includes(task.status)) ?? active.find(task => ['running','planning'].includes(task.status)) ?? active[0]
  const waiting = active.filter(task => task.status === 'awaiting_approval').length
  const needInput = active.filter(task => task.status === 'awaiting_input').length
  const recent = overview?.notifications[0]
  const recentSuccess = recent?.kind === 'completed' && !overview?.recent_agent_tasks?.find(task => task.id === recent.task_id)?.current_step.includes('unverified') && !!recent.created_at && Date.now() - Date.parse(recent.created_at) < 5 * 60 * 1000
  const deferred = first?.status === 'pending' && !!first.provider_resume_at
  const state = error ? 'error' : deferred ? 'working' : waiting || needInput ? 'waiting' : active.some(task => task.status === 'running' || task.status === 'planning') ? 'working' : recentSuccess ? 'success' : 'idle'
  async function control(action: 'pause' | 'resume' | 'cancel') {
    if (!first) return
    if (action === 'cancel' && !window.confirm(`Stop ${first.goal}? Completed actions remain.`)) return
    try { await taskAction(first.id, action); setOverview(await getOverview()) }
    catch { setError('Could not update the task. Open Task Center for details.') }
  }
  function queued(task: AgentTask) {
    setSubmitted(task); setMacIntent(null); setOrganize(null); setPermission(null); setPrompt(''); setLocation(''); setOptionsOpen(false)
    void getOverview().then(setOverview).catch(() => {})
  }
  async function submit(confirmedLocation?: LocalLocation) {
    const goal = prompt.trim()
    if (!goal || submitting) return
    setError('')
    const mac = detectMacGoal(goal)
    if (mac) { setMacIntent(mac); return }
    const folder = screenshotDestination(goal)
    if (folder) { setOrganize(folder); return }
    if (mode === 'chat') { tell(`prompt:${goal}`); setPrompt(''); return }
    const inferredLocation = personalLocation(goal)
    const selectedLocation = confirmedLocation || location
    const sourceLocation = photoBoothSource(goal)
    const kind = mode === 'auto' ? (selectedLocation || inferredLocation ? 'general' : goalKind(goal)) : mode
    if (kind === 'general' && inferredLocation && !selectedLocation && !confirmedLocation) {
      setDelivery(personalDelivery(goal)); setPermission(inferredLocation); return
    }
    if (kind === 'general' && selectedLocation && sourceLocation && !confirmedLocation) {
      setDelivery('changes'); setPermission(selectedLocation); return
    }
    if (kind === 'general' && !selectedLocation && needsPersonalFolder(goal)) {
      setOptionsOpen(true); setError('Choose the personal folder Cado may use for this goal.'); return
    }
    const selectedProject = projectId || (overview?.projects.length === 1 ? overview.projects[0].id : '')
    if (kind === 'coding' && !selectedProject) {
      setMode('coding'); setOptionsOpen(true); setError('Select an authorized project for this goal.'); return
    }
    setSubmitting(true)
    try { queued(await createTask(goal, kind, kind === 'coding' ? selectedProject : undefined, 2,
      crypto.randomUUID(), 'review', [], 'changes', 'standard', '', kind === 'general' && selectedLocation ? selectedLocation : undefined, delivery, undefined, kind === 'general' && sourceLocation ? sourceLocation : undefined)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not start task.') }
    finally { setSubmitting(false) }
  }
  return <div className={`companion companion-${state}`}><div className="companion-top"><strong>cado<span>.</span></strong><button onClick={() => tell('hide')} aria-label="Hide companion">×</button></div><button className="companion-mascot" onClick={() => tell('open')} aria-label="Open Cado"><Mascot size="medium"/></button><p className="companion-status">{error || (deferred ? 'Task saved · resumes automatically' : waiting ? `${waiting} approval${waiting === 1 ? '' : 's'} needed` : needInput ? `${needInput} question${needInput === 1 ? '' : 's'} to answer` : active.length ? `${active.length} agent task${active.length === 1 ? '' : 's'} active` : recentSuccess ? 'A task just finished ✳' : 'Here when you need me')}</p>{first && <div className="companion-task"><button className="companion-goal" onClick={() => tell(`task:${first.id}`)}>{first.goal}</button><small>{neutralAIText(first.current_step || first.status)}</small>{deferred && <small>Next attempt {new Date(first.provider_resume_at! * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})}</small>}<div>{['running','planning','pending'].includes(first.status) && <button onClick={() => void control('pause')}>Pause</button>}{first.status === 'paused' && <button onClick={() => void control('resume')}>Resume</button>}{first.status === 'awaiting_approval' && <button onClick={() => tell(`task:${first.id}`)}>Review approval</button>}{first.status === 'awaiting_input' && <button onClick={() => tell(`task:${first.id}`)}>Answer question</button>}{!['completed','failed','cancelled'].includes(first.status) && <button onClick={() => void control('cancel')}>Stop</button>}{['completed','failed','cancelled'].includes(first.status) && <><button onClick={() => tell(`task:${first.id}`)}>View result</button><button onClick={() => setSubmitted(null)}>Dismiss</button></>}</div></div>}{macIntent ? <MacControlPanel intent={macIntent} onClose={() => setMacIntent(null)} onQueued={queued}/> : organize ? <ScreenshotOrganizer destination={organize} onClose={() => setOrganize(null)} onQueued={queued}/> : <><button className="companion-options" aria-expanded={optionsOpen} onClick={() => setOptionsOpen(!optionsOpen)}>{optionsOpen ? 'Hide task options' : 'Task options'}</button>{optionsOpen && <div className="companion-mode"><select aria-label="Companion mode" value={mode} onChange={event => setMode(event.target.value as typeof mode)}><option value="auto">Agent · Choose tools automatically</option><option value="general">General task</option><option value="research">Research</option><option value="coding">Coding project</option><option value="browser">Browser workflow</option><option value="chat">Chat · Ask a question</option></select>{mode === 'coding' && <select aria-label="Authorized project" value={projectId} onChange={event => setProjectId(event.target.value)}><option value="">Select a project</option>{overview?.projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}</select>}{(mode === 'auto' || mode === 'general') && <><select aria-label="Personal folder access" value={location} onChange={event => { setLocation(event.target.value as LocalLocation | ''); setDelivery(personalDelivery(prompt)) }}><option value="">Personal files · No access selected</option><option value="desktop">Allow Desktop for this goal</option><option value="downloads">Allow Downloads for this goal</option><option value="documents">Allow Documents for this goal</option><option value="pictures">Allow Pictures for this goal</option></select>{location && <><small>File and folder names may be sent to the AI engine. Moves require review.</small><select aria-label="File access level" value={delivery} onChange={event => setDelivery(event.target.value as ProjectDelivery)}><option value="changes">Create and move files</option><option value="inspection">Inspect names only</option></select></>}</>}</div>}<form onSubmit={event => { event.preventDefault(); void submit() }}><input aria-label="Quick prompt" placeholder={mode === 'chat' ? 'Ask Cado…' : 'Give Cado a goal…'} value={prompt} onChange={e => { setPrompt(e.target.value); setPermission(null) }}/><VoiceControls response="" onTranscript={text => {setPrompt(text);setPermission(null)}} busy={submitting} inputEnabled={preferences?.voice_input_enabled !== false} showOutput={false}/><button type="submit" disabled={submitting || !prompt.trim()} aria-label={mode === 'chat' ? 'Open with prompt' : 'Run task'}>↗</button></form>{permission && <section className="goal-permission" aria-label="Folder access request"><strong>Allow {permission} access for this goal?</strong><p>File and folder names may be sent to the AI engine to plan the work. Moves and copies require review.</p>{photoBoothSource(prompt) && <p>Also allow read-only Pictures access for the Photo Booth copy source. Original files stay in place.</p>}<button disabled={submitting} onClick={() => void submit(permission)}>Allow and start</button><button disabled={submitting} onClick={() => setPermission(null)}>Cancel</button></section>}</>}<div className="companion-links"><button onClick={() => tell('tasks')}>Tasks {active.length ? `· ${active.length}` : ''}</button><button onClick={() => tell('voice')}>Voice</button><button onClick={() => tell('open')}>Open app ↗</button></div></div>
}
