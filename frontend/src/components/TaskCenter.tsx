import { personalLocation, photoBoothSource } from '../lib/goalRouting'
import MacControlPanel from './MacControlPanel'
import { detectMacGoal, type MacIntent } from '../lib/macGoals'
import { neutralAIText } from '../lib/api'
import { useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpen, Check, Clock3, Code2, FileText, FolderOpen, Pause, Play, Plus, Search, ShieldCheck, Sparkles, Square, Trash2, X } from 'lucide-react'
import { downloadText } from '../lib/native'
import TaskEvidence from './TaskEvidence'
import { emergencyStop, type ProjectAutonomy, type ProjectCheck, type ProjectDelivery, type ResearchDepth, type LocalLocation } from '../lib/api'
import { answerClarification, createTask, getScheduledHistory, createScheduledTask, decideApproval, deleteScheduledTask, getDocument, getTask, inspectProject, listDocuments, listProjects, listScheduledTasks, listTasks, postTaskFeedback, registerProject, removeProject, scheduledTaskAction, taskAction, type AgentTask, type AppSettings, type WorkingProfile, type DocumentDetail, type DocumentSummary, type Project, type ProjectInspection, type ScheduledTask, type TaskDetail } from '../lib/api'

type Mode = 'all' | 'research' | 'coding'
const sample = {
  all: 'Describe a goal for Cado to work on…',
  research: 'Research three AI developer-tool ideas and save a cited comparison report…',
  coding: 'Describe a change to make in the selected project…',
}
const heading = { all: 'Task Center', research: 'Research workspace', coding: 'Project workspace' }
const subtitle = { all: 'Give Cado a goal. Follow every real step.', research: 'Find sources, read pages, and create cited reports.', coding: 'Inspect a project, review code changes, and verify tests.' }

export default function TaskCenter({ mode, initialGoal = '', taskId, preferences, profile }: { mode: Mode; initialGoal?: string; taskId?: string; preferences?: AppSettings | null; profile?: WorkingProfile | null }) {
  const [tasks, setTasks] = useState<AgentTask[]>([])
  const [selected, setSelected] = useState<TaskDetail | null>(null)
  const [goal, setGoal] = useState(initialGoal)
  const [macIntent, setMacIntent] = useState<MacIntent | null>(null)
  const [filter, setFilter] = useState('all')
  const [taskSearch, setTaskSearch] = useState('')
  const [researchDepth, setResearchDepth] = useState<ResearchDepth>('standard')
  const [researchFocus, setResearchFocus] = useState('')
  const [kind, setKind] = useState<AgentTask['kind']>('general')
  const [priority, setPriority] = useState(preferences?.default_priority ?? 2)
  const [autonomy, setAutonomy] = useState<ProjectAutonomy>(profile?.autonomy ?? 'review')
  const [requiredChecks, setRequiredChecks] = useState<ProjectCheck[]>([])
  const [localSource, setLocalSource] = useState<LocalLocation | ''>('')
  const [localLocation, setLocalLocation] = useState<LocalLocation | ''>('')
  const [localDelivery, setLocalDelivery] = useState<ProjectDelivery>('changes')
  const [delivery, setDelivery] = useState<ProjectDelivery>('changes')
  const [scheduleAt, setScheduleAt] = useState('')
  const [scheduleRepeat, setScheduleRepeat] = useState<ScheduledTask['repeat_rule']>('none')
  const [feedbackText, setFeedbackText] = useState('')
  const [clarificationText, setClarificationText] = useState('')
  const [schedules, setSchedules] = useState<ScheduledTask[]>([])
  const [scheduleHistory, setScheduleHistory] = useState<{id:string; tasks:AgentTask[]} | null>(null)
  const requestId = useRef<string | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [projectId, setProjectId] = useState(preferences?.default_project_id ?? '')
  const [projectPath, setProjectPath] = useState('')
  const [inspection, setInspection] = useState<ProjectInspection | null>(null)
  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  const [preview, setPreview] = useState<DocumentDetail | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const effectiveKind = mode === 'research' ? 'research' : mode === 'coding' ? 'coding' : kind
  async function refresh() {
    try {
      const [nextTasks, nextProjects, nextDocuments] = await Promise.all([listTasks(mode === 'all' ? '' : effectiveKind), listProjects(), listDocuments()])
      setTasks(nextTasks); setProjects(nextProjects); setDocuments(nextDocuments)
      if (mode === 'all') setSchedules(await listScheduledTasks())
      if (selected) { const next = await getTask(selected.id); setSelected(current => current?.id === next.id ? next : current) }
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load tasks.') }
  }
  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 2000); return () => window.clearInterval(timer) }, [mode, effectiveKind, selected?.id])
  useEffect(() => {
    const id = taskId || new URLSearchParams(window.location.search).get('task')
    if (id) void getTask(id).then(setSelected).catch(() => setError('Could not open the task from this notification.'))
  }, [taskId])
  useEffect(() => { if (initialGoal) { setGoal(initialGoal); setLocalLocation(personalLocation(initialGoal) ?? ''); setLocalSource(photoBoothSource(initialGoal) ?? ''); requestId.current = null } }, [initialGoal])
  useEffect(() => {
    if (!selected?.id || typeof EventSource === 'undefined') return
    const stream = new EventSource(`/api/tasks/${encodeURIComponent(selected.id)}/events`)
    stream.onmessage = () => {
      void getTask(selected.id).then(task => { setSelected(current => current?.id === task.id ? task : current); if (['completed', 'failed', 'cancelled'].includes(task.status)) stream.close() }).catch(() => stream.close())
      void listTasks(mode === 'all' ? '' : effectiveKind).then(setTasks).catch(() => {})
    }
    return () => stream.close()
  }, [selected?.id, mode, effectiveKind])

  async function submit() {
    if (!goal.trim() || busy) return
    const mac = effectiveKind === 'general' && !localLocation ? detectMacGoal(goal) : null
    if (mac) { setMacIntent(mac); return }
    if (effectiveKind === 'coding' && !projectId) { setError('Register and select a project first.'); return }
    setBusy(true); setError('')
    try {
      requestId.current ??= crypto.randomUUID()
      const coding = effectiveKind === 'coding'
      const task = await createTask(goal.trim(), effectiveKind, coding ? projectId : undefined, priority,
        requestId.current, coding ? autonomy : 'review', coding ? requiredChecks : [], coding ? delivery : 'changes', researchDepth, effectiveKind === 'research' ? researchFocus : '', effectiveKind === 'general' && localLocation ? localLocation : undefined, localDelivery, undefined, effectiveKind === 'general' && localSource ? localSource : undefined)
      requestId.current = null
      setGoal(''); setLocalLocation(''); setLocalSource(''); setSelected(await getTask(task.id)); await refresh()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not create task.') }
    finally { setBusy(false) }
  }
  async function schedule() {
    if (!goal.trim() || !scheduleAt || busy) return
    if (effectiveKind === 'general' && localLocation) { setError('Personal folder access is granted for one immediate goal.'); return }
    if (effectiveKind === 'coding') { setError('Scheduled coding tasks need a selected project and are not supported yet.'); return }
    const when = new Date(scheduleAt)
    if (Number.isNaN(when.valueOf())) { setError('Choose a valid schedule time.'); return }
    setBusy(true); setError('')
    try {
      await createScheduledTask(effectiveKind === 'research' && researchFocus.trim() ? `${goal.trim()}\nResearch focus: ${researchFocus.trim()}` : goal.trim(), effectiveKind, when.toISOString(), scheduleRepeat, priority)
      setGoal(''); setScheduleAt(''); await refresh()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not schedule task.') }
    finally { setBusy(false) }
  }
  async function changeSchedule(item: ScheduledTask, action: 'pause' | 'resume' | 'delete') {
    try {
      if (action === 'delete') { if (!window.confirm('Remove this schedule? Already created agent tasks remain.')) return; await deleteScheduledTask(item.id) }
      else await scheduledTaskAction(item.id, action)
      await refresh()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not update schedule.') }
  }
  async function rateTask(helpful: boolean) {
    if (!selected) return
    try {
      await postTaskFeedback(selected.id, helpful, feedbackText)
      setFeedbackText(''); setSelected(await getTask(selected.id))
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not save feedback.') }
  }
  async function act(action: 'pause' | 'resume' | 'cancel' | 'retry') {
    if (!selected) return
    if (action === 'cancel' && !window.confirm('Cancel this task? Completed actions will remain.')) return
    try { setSelected(await taskAction(selected.id, action)); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not update task.') }
  }
  async function decide(id: string, approve: boolean) {
    if (approve && !window.confirm('Approve this exact action? Review the tool and any code diff below first.')) return
    try { setSelected(await decideApproval(id, approve)); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not decide approval.') }
  }
  async function stopAll() {
    if (!window.confirm('Stop all agent tasks and hold the queue? You can reenable it in Settings.')) return
    try { await emergencyStop(); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not stop agent work.') }
  }
  async function addProject() {
    if (!projectPath.trim()) return
    if (!window.confirm(`Allow Cado to inspect this project folder?\n\n${projectPath.trim()}`)) return
    try { const project = await registerProject(projectPath.trim()); setProjectId(project.id); setProjectPath(''); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not register project.') }
  }
  async function inspect() {
    if (!projectId) return
    try { setInspection(await inspectProject(projectId)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not inspect project.') }
  }
  async function remove() {
    if (!projectId || !window.confirm('Remove this project from Cado? Its files will stay on disk.')) return
    try { await removeProject(projectId); setProjectId(''); setInspection(null); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not remove project.') }
  }
  async function openDocument(id: string) {
    try { setPreview(await getDocument(id)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not open report.') }
  }
  const visibleTasks = tasks.filter(t => (filter === 'all' || t.status === filter || (filter === 'blocked' && (t.provider_resume_at || t.status === 'failed' && /blocked|rate limit|throttl|not configured|rejected/i.test(t.error)))) && t.goal.toLowerCase().includes(taskSearch.toLowerCase()))
  const displayStatus = (item: AgentTask) => item.status === 'completed' && item.current_step.includes('unverified') ? 'completed with limitations' : item.provider_resume_at && item.status === 'pending' ? 'waiting for provider' : item.status === 'failed' && /blocked|rate limit|throttl|not configured|rejected/i.test(item.error) ? 'blocked' : item.status.replaceAll('_', ' ')
  const question = selected?.status === 'awaiting_input' ? [...selected.events].reverse().find(event => event.kind === 'clarification_requested') : undefined
  async function respond() {
    if (!selected || !question || !clarificationText.trim() || busy) return
    setBusy(true)
    try { setSelected(await answerClarification(selected.id, question.id, clarificationText.trim())); setClarificationText(''); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not resume task.') } finally { setBusy(false) }
  }
  const pending = selected?.approvals.find(item => item.status === 'pending')
  const browserEvent = [...(selected?.events ?? [])].reverse().find(item => item.kind === 'tool_result' && String(item.detail.tool ?? '').startsWith('browser_'))
  const browserResult = browserEvent?.detail.result as { url?: string; title?: string; text?: string; page?: { url?: string; title?: string; text?: string } } | undefined
  const browserPage = browserResult?.page ?? browserResult
  const screenshotEvent = [...(selected?.events ?? [])].reverse().find(item => item.kind === 'tool_result' && item.detail.tool === 'browser_screenshot')
  const testRuns = selected?.events.filter(item => item.kind === 'tool_result' && ['run_tests', 'run_project_check'].includes(String(item.detail.tool))) ?? []
  const inspectedFiles = Array.from(new Set((selected?.events ?? []).flatMap(item => {
    if (item.kind !== 'tool_result') return []
    if (item.detail.tool === 'read_project_file') return [String((item.detail.result as { path?: string } | undefined)?.path ?? '')]
    if (item.detail.tool === 'inspect_project') return Object.keys((item.detail.result as { config_and_relevant_files?: Record<string, string> } | undefined)?.config_and_relevant_files ?? {})
    return []
  }).filter(Boolean)))
  return <div className="task-page">{macIntent && <div className="organizer-overlay"><MacControlPanel intent={macIntent} onClose={() => setMacIntent(null)} onQueued={task => { setMacIntent(null); setGoal(''); void getTask(task.id).then(setSelected); void refresh() }}/></div>}<div className="task-hero"><div><p className="eyebrow">CADO AT WORK</p><h1>{heading[mode]}</h1><p>{subtitle[mode]}</p></div><div className="task-hero-icon">{mode === 'coding' ? <Code2 size={30}/> : mode === 'research' ? <Search size={30}/> : <Sparkles size={30}/>}</div></div>
    {preferences?.agent_queue_enabled === false && <p className="queue-held" role="status">The agent queue is held. Reenable execution in Settings → Autonomy & safety.</p>}{error && <div className="error-banner" role="alert"><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss"><X size={16}/></button></div>}
    {mode === 'coding' && <section className="task-panel project-panel"><div className="task-section-title"><h2>Approved projects</h2><span>Only folders you add here can be inspected.</span></div><div className="project-register"><input value={projectPath} onChange={event => setProjectPath(event.target.value)} placeholder="/Users/you/Desktop/my-project" aria-label="Project folder path"/><button onClick={() => void addProject()}><Plus size={16}/> Add folder</button></div><div className="project-select"><select value={projectId} onChange={event => { setProjectId(event.target.value); setInspection(null); requestId.current = null }} aria-label="Select project"><option value="">Select a project</option>{projects.map(item => <option value={item.id} key={item.id}>{item.name} — {item.path}</option>)}</select><button onClick={() => void inspect()} disabled={!projectId}><FolderOpen size={16}/> Inspect</button><button onClick={() => void remove()} disabled={!projectId} aria-label="Remove selected project"><Trash2 size={16}/></button></div>{inspection && <div className="project-inspection"><strong>{inspection.name}</strong><p>{inspection.files.length} accessible files · {Object.entries(inspection.languages).map(([ext, count]) => `${ext} ${count}`).join(', ') || 'No detected source extensions'}</p><p>Git: {inspection.git.branch || 'Unavailable'} {inspection.git.status && `· ${inspection.git.status.trim().split('\n').length} changed paths`}</p><details><summary>Files and configuration</summary><pre>{inspection.files.join('\n')}</pre>{Object.entries(inspection.config_and_relevant_files).map(([name, content]) => <details key={name}><summary>{name}</summary><pre>{content}</pre></details>)}</details></div>}</section>}
    {effectiveKind === 'coding' && <section className="task-panel detail-section">
      <h3>Project task permissions</h3>
      <select aria-label="Project deliverable" value={delivery} onChange={event => {
        requestId.current = null
        setDelivery(event.target.value as ProjectDelivery)
      }}>
        <option value="changes">Deliver verified project changes</option>
        <option value="inspection">Inspect and save a report</option>
      </select>
      <select aria-label="Project autonomy" value={autonomy} onChange={event => {
        requestId.current = null
        setAutonomy(event.target.value as ProjectAutonomy)
      }}>
        <option value="review">Review every edit and check</option>
        <option value="workspace">Allow workspace edits, review checks</option>
        <option value="trusted">Allow workspace edits and trusted project checks</option>
      </select>
      {autonomy === 'trusted' && <p>Project checks run code with your macOS user permissions. Use this setting for trusted projects.</p>}
      <fieldset><legend>Checks required for completion</legend>
        {(['pytest', 'npm_test', 'npm_build', 'npm_lint', 'npm_smoke'] as const).map(check =>
          <label key={check}><input type="checkbox" checked={requiredChecks.includes(check)} onChange={() => {
            requestId.current = null
            setRequiredChecks(previous => previous.includes(check) ? previous.filter(item => item !== check) : [...previous, check])
          }} /> {check.replace('_', ' ')} </label>)}
      </fieldset>
    </section>}
    {effectiveKind === 'research' && <section className="task-panel research-scope"><h3>Research depth and scope</h3><label>Depth<select aria-label="Research depth" value={researchDepth} onChange={e => { setResearchDepth(e.target.value as ResearchDepth); requestId.current = null }}><option value="quick">Quick · up to 8 tool calls</option><option value="standard">Standard · up to 12 tool calls</option><option value="thorough">Thorough · up to 20 tool calls</option></select></label><label>Focus (optional)<input value={researchFocus} onChange={e => { setResearchFocus(e.target.value); requestId.current = null }} maxLength={500} placeholder="Sources, dates, region or criteria to prioritize"/></label><p>All depths require retrieved sources and claim evidence. Provider and time limits still apply.</p></section>}
    {effectiveKind === 'general' && <section className="task-panel detail-section"><h3>Personal folder access</h3><p>Optional, for this goal only. File and folder names may be sent to the AI engine to plan work.</p><label>Folder<select aria-label="Personal folder access" value={localLocation} onChange={event => { setLocalLocation(event.target.value as LocalLocation | ''); requestId.current = null }}><option value="">No personal folder access</option><option value="desktop">Desktop</option><option value="downloads">Downloads</option><option value="documents">Documents</option><option value="pictures">Pictures</option></select></label>{localLocation && <label>Access<select aria-label="Personal file access level" value={localDelivery} onChange={event => { setLocalDelivery(event.target.value as ProjectDelivery); if (event.target.value === 'inspection') setLocalSource(''); requestId.current = null }}><option value="changes">Create and move files (moves require review)</option><option value="inspection">Inspect names only</option></select></label>}{localLocation && localDelivery === 'changes' && <label>Optional read-only copy source<select aria-label="Copy source folder" value={localSource} onChange={event => {setLocalSource(event.target.value as LocalLocation | '');requestId.current=null}}><option value="">Same approved folder</option><option value="desktop">Desktop</option><option value="downloads">Downloads</option><option value="documents">Documents</option><option value="pictures">Pictures</option></select></label>}</section>}
    <section className="task-panel task-create"><div className="task-section-title"><h2>Start a {mode === 'all' ? 'task' : mode === 'research' ? 'research task' : 'coding task'}</h2><span>Real work appears in the timeline below.</span></div>{mode === 'all' && <select value={kind} onChange={event => { setKind(event.target.value as AgentTask['kind']); requestId.current = null }} aria-label="Task type"><option value="general">General</option><option value="research">Research</option><option value="coding">Coding</option><option value="browser">Browser</option></select>}{mode === 'all' && kind === 'coding' && <select value={projectId} onChange={event => { setProjectId(event.target.value); requestId.current = null }} aria-label="Select project"><option value="">Select a project</option>{projects.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}</select>}<select value={priority} onChange={event => { setPriority(Number(event.target.value)); requestId.current = null }} aria-label="Task priority"><option value={1}>Low priority</option><option value={2}>Normal priority</option><option value={3}>High priority</option></select><div className="task-input"><textarea value={goal} onChange={event => { setGoal(event.target.value); requestId.current = null }} placeholder={sample[mode]} rows={3} aria-label="Task goal" maxLength={4000}/><button onClick={() => void submit()} disabled={!goal.trim() || busy}>{busy ? 'Starting…' : 'Start task'}<ArrowRight size={17}/></button></div></section>
    {mode === 'all' && <section className="task-panel scheduled-panel"><div className="task-section-title"><h2>Scheduled agent work</h2><span>Runs while Cado is open</span></div><p>Use the goal and task type above, then choose when Cado should queue it. Missed recurring runs queue once on the next start. {preferences?.proactivity_mode && preferences.proactivity_mode !== 'proactive' ? 'Scheduled dispatch is held until Proactive mode is enabled.' : 'Scheduled research uses standard depth.'}</p><div className="schedule-controls"><input type="datetime-local" aria-label="Run at" value={scheduleAt} onChange={event => setScheduleAt(event.target.value)}/><select aria-label="Repeat schedule" value={scheduleRepeat} onChange={event => setScheduleRepeat(event.target.value as ScheduledTask['repeat_rule'])}><option value="none">Once</option><option value="daily">Daily</option><option value="weekly">Weekly</option></select><button onClick={() => void schedule()} disabled={!goal.trim() || !scheduleAt || busy || effectiveKind === 'coding'}>Schedule goal</button></div>{schedules.length === 0 ? <p>No scheduled agent work yet.</p> : <div className="schedule-list">{schedules.map(item => <div key={item.id}><strong>{item.goal}</strong><small>{item.kind} · {item.status} · {new Date(item.due_at).toLocaleString()} · {item.repeat_rule}</small><div>{item.last_task_id && <button onClick={() => void getTask(item.last_task_id!).then(setSelected).catch(() => setError('Could not open scheduled run.'))}>View last run</button>}<button onClick={() => void getScheduledHistory(item.id).then(items => setScheduleHistory({id:item.id,tasks:items})).catch(() => setError('Could not load schedule history.'))}>History</button>{item.status === 'active' && <button onClick={() => void changeSchedule(item, 'pause')}>Pause</button>}{item.status === 'paused' && <button onClick={() => void changeSchedule(item, 'resume')}>Resume</button>}<button onClick={() => void changeSchedule(item, 'delete')}>Remove</button></div>{scheduleHistory?.id === item.id && <div className="schedule-history">{scheduleHistory.tasks.length ? scheduleHistory.tasks.map(run => <button key={run.id} onClick={() => void getTask(run.id).then(setSelected).catch(() => setError('Could not open scheduled run.'))}>{new Date(run.created_at).toLocaleString()} · {displayStatus(run)}</button>) : <small>No runs yet.</small>}<button onClick={() => setScheduleHistory(null)}>Close history</button></div>}</div>)}</div>}</section>}
    {mode === 'all' &&
      <button className="document-row" onClick={() => void stopAll()}><Square size={16}/> Stop all agent work</button>}
    <div className="task-columns"><section className="task-panel task-list"><div className="task-section-title"><h2>{mode === 'research' ? 'Research tasks' : mode === 'coding' ? 'Coding tasks' : 'All tasks'}</h2><span>{visibleTasks.length}</span></div><div className="task-filters"><input aria-label="Search agent tasks" placeholder="Find a goal…" value={taskSearch} onChange={e => setTaskSearch(e.target.value)}/><select aria-label="Filter by task status" value={filter} onChange={e => setFilter(e.target.value)}><option value="all">All statuses</option>{['pending','planning','running','paused','awaiting_approval','awaiting_input','completed','failed','blocked','cancelled'].map(state=><option key={state} value={state}>{state.replaceAll('_',' ')}</option>)}</select></div>{visibleTasks.length === 0 ? <div className="task-empty"><Clock3 size={25}/><p>No tasks yet. Start with a goal above.</p></div> : visibleTasks.map(item => <button key={item.id} className={`task-list-item ${selected?.id === item.id ? 'selected' : ''}`} onClick={() => void getTask(item.id).then(setSelected).catch(() => setError('Could not load task.'))}><span className={`task-status-dot ${item.status}`}/><span><strong>{item.goal}</strong><small>{item.kind} · {displayStatus(item)}</small></span><ArrowRight size={15}/></button>)}</section>
    <section className="task-panel task-detail">{!selected ? <div className="task-empty"><BookOpen size={26}/><p>Select a task to see its actual work.</p></div> : <><div className="detail-top"><div><span className={`task-state ${selected.status}`}>{displayStatus(selected)}</span><h2>{selected.goal}</h2></div><div className="detail-actions">{['running', 'planning', 'pending'].includes(selected.status) && <button onClick={() => void act('pause')} title="Pause"><Pause size={16}/></button>}{selected.status === 'paused' && <button onClick={() => void act('resume')} title="Resume"><Play size={16}/></button>}{selected.status === 'failed' && selected.attempts < 3 && <button onClick={() => void act('retry')} title="Retry"><Play size={16}/></button>}{!['completed', 'failed', 'cancelled'].includes(selected.status) && <button onClick={() => void act('cancel')} title="Cancel"><Square size={16}/></button>}</div></div><div className="task-metadata"><small>Created {new Date(selected.created_at).toLocaleString()}</small><small>Updated {new Date(selected.updated_at).toLocaleString()}</small><small>{selected.tool_calls} tool calls · {selected.scope?.autonomy || 'review'} scope · {selected.kind}</small>{selected.scope?.project_path && <small>{selected.scope.project_path}</small>}{selected.scope?.research_depth && <small>{selected.scope.research_depth} research</small>}{selected.scope?.research_focus && <small>{selected.scope.research_focus}</small>}</div>{selected.current_step && <p className="current-step"><Sparkles size={15}/>{selected.current_step}</p>}{selected.status === 'pending' && selected.provider_resume_at && <p>Next provider attempt: {new Date(selected.provider_resume_at * 1000).toLocaleString()}</p>}<>{question && <div className="approval-box"><div><Sparkles size={19}/><strong>Clarification needed</strong></div><p>{String(question.detail.question || question.summary)}</p><p>Recommended: {String(question.detail.recommended || 'Provide the missing detail.')}</p><label>Your answer<textarea value={clarificationText} onChange={e => setClarificationText(e.target.value)} maxLength={1000} rows={3} placeholder="Keep the answer within the approved goal and scope."/></label><button disabled={busy || !clarificationText.trim()} onClick={() => void respond()}>Answer and resume</button></div>}</>{pending && <div className="approval-box"><div><ShieldCheck size={19}/><strong>Approval needed</strong></div><p>Cado wants to run <b>{pending.tool_name}</b>. Review the action and any diff below.</p><pre>{JSON.stringify(pending.arguments, null, 2)}</pre><div><button onClick={() => void decide(pending.id, false)}>Reject</button><button onClick={() => void decide(pending.id, true)}>Approve action</button></div></div>}{selected.kind === 'browser' && <div className="detail-section"><h3>Managed browser</h3><p>Private session · {selected.status === 'awaiting_approval' ? 'waiting for approval' : selected.status}</p><p>Current page: {browserPage?.url || 'Not opened yet'}</p>{browserPage?.title && <strong>{browserPage.title}</strong>}{browserPage?.text && <details><summary>Visible page text</summary><pre>{browserPage.text}</pre></details>}{screenshotEvent && <img className="browser-screenshot" src={`/api/tasks/${selected.id}/screenshot?v=${screenshotEvent.id}`} alt="Captured browser page"/>}<small>Cookies are temporary. After a restart, inspect the page again before any approved submission.</small></div>}{selected.plan.length > 0 && <div className="detail-section"><h3>Plan</h3><ol>{selected.plan.map((step, index) => <li key={index}>{step}</li>)}</ol></div>}{['completed','failed'].includes(selected.status) && <div className="detail-section task-feedback"><h3>Help Cado improve</h3><p>Rate this result or add a correction. Only related future plans may use your explicit correction.</p><input aria-label="Task correction" value={feedbackText} onChange={event => setFeedbackText(event.target.value)} maxLength={1000} placeholder="What should Cado do differently? (optional)"/><div><button onClick={() => void rateTask(true)}>Helpful</button><button onClick={() => void rateTask(false)}>Not helpful</button></div>{selected.feedback?.map(item => <small key={item.id}>{item.helpful ? 'Helpful' : 'Not helpful'}{item.correction ? ` · ${item.correction}` : ''}</small>)}</div>}{selected.error && <div className="detail-error">{neutralAIText(selected.error)}</div>}{selected.result && <div className="detail-result"><Check size={17}/><span>{selected.result}</span></div>}<TaskEvidence key={selected.id} taskId={selected.id}/>{selected.changes.length > 0 && <div className="detail-section"><h3>Code review</h3>{selected.changes.map(change => <details key={change.id} open={change.status === 'proposed'}><summary>{change.status} · proposed diff</summary><pre className="diff-view">{change.diff}</pre></details>)}</div>}{inspectedFiles.length > 0 && <div className="detail-section"><h3>Files inspected</h3><div className="inspected-files">{inspectedFiles.map(name => <span key={name}>{name}</span>)}</div></div>}{testRuns.length > 0 && <div className="detail-section"><h3>Test results</h3>{testRuns.map(run => { const result = run.detail.result as { command?: string; passed?: boolean; timed_out?: boolean; output?: string } | undefined; return <details key={run.id} open={!result?.passed}><summary>{result?.passed ? 'Passed' : result?.timed_out ? 'Timed out' : 'Failed'} · {result?.command ?? 'pytest'}</summary><pre className="test-output">{result?.output ?? 'No output captured'}</pre></details> })}</div>}{selected.sources.length > 0 && <div className="detail-section"><h3>Sources collected</h3>{selected.sources.map(source => <div className="source-item" key={source.url}><a href={source.url} target="_blank" rel="noreferrer">{source.title || source.url}</a><small>{source.retrieved_at} · {source.content ? 'Page read' : 'Search result only'}</small><p>{source.snippet}</p>{source.content && <details><summary>Retrieved text</summary><pre>{source.content}</pre></details>}</div>)}</div>}{selected.documents.length > 0 && <div className="detail-section"><h3>Reports</h3>{selected.documents.map(doc => <button className="document-row" key={doc.id} onClick={() => void openDocument(doc.id)}><FileText size={17}/>{doc.name}<ArrowRight size={15}/></button>)}</div>}{selected.events.length > 0 && <div className="detail-section"><details><summary>Activity · {selected.events.length} recorded events</summary><div className="task-timeline">{selected.events.map(event => <div key={event.id}><i/><span><strong>{neutralAIText(event.summary)}</strong><small>{new Date(event.created_at).toLocaleString()}</small></span></div>)}</div></details></div>}</>}</section></div>
    {mode === 'research' && documents.length > 0 && <section className="task-panel all-documents"><div className="task-section-title"><h2>Saved reports</h2><span>{documents.length}</span></div>{documents.map(doc => <button className="document-row" key={doc.id} onClick={() => void openDocument(doc.id)}><FileText size={17}/>{doc.name}<ArrowRight size={15}/></button>)}</section>}
    {preview && <div className="document-modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) setPreview(null) }}><div className="document-modal" role="dialog" aria-modal="true" aria-label={preview.name}><div><h2>{preview.name}</h2><button onClick={() => setPreview(null)} aria-label="Close"><X size={20}/></button></div><small>{preview.path}</small><button className="secondary-button" onClick={() => downloadText(`${preview.name}.${preview.kind === 'markdown' ? 'md' : 'txt'}`, preview.content)}>Export report</button><pre>{preview.content}</pre></div></div>}
  </div>
}
