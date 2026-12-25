import { useEffect, useState } from 'react'
import { ArrowRight, BookOpen, Check, Clock3, Code2, FileText, FolderOpen, Pause, Play, Plus, Search, ShieldCheck, Sparkles, Square, Trash2, X } from 'lucide-react'
import { createTask, decideApproval, getDocument, getTask, inspectProject, listDocuments, listProjects, listTasks, registerProject, removeProject, taskAction, type AgentTask, type DocumentDetail, type DocumentSummary, type Project, type ProjectInspection, type TaskDetail } from '../lib/api'

type Mode = 'all' | 'research' | 'coding'
const sample = {
  all: 'Describe a goal for Cado to work on…',
  research: 'Research three AI developer-tool ideas and save a cited comparison report…',
  coding: 'Describe a change to make in the selected project…',
}
const heading = { all: 'Task Center', research: 'Research workspace', coding: 'Project workspace' }
const subtitle = { all: 'Give Cado a goal. Follow every real step.', research: 'Find sources, read pages, and create cited reports.', coding: 'Inspect a project, review code changes, and verify tests.' }

export default function TaskCenter({ mode }: { mode: Mode }) {
  const [tasks, setTasks] = useState<AgentTask[]>([])
  const [selected, setSelected] = useState<TaskDetail | null>(null)
  const [goal, setGoal] = useState('')
  const [kind, setKind] = useState<AgentTask['kind']>('general')
  const [projects, setProjects] = useState<Project[]>([])
  const [projectId, setProjectId] = useState('')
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
      if (selected) setSelected(await getTask(selected.id))
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load tasks.') }
  }
  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 2000); return () => window.clearInterval(timer) }, [mode, effectiveKind, selected?.id])

  async function submit() {
    if (!goal.trim() || busy) return
    if (effectiveKind === 'coding' && !projectId) { setError('Register and select a project first.'); return }
    setBusy(true); setError('')
    try {
      const task = await createTask(goal.trim(), effectiveKind, effectiveKind === 'coding' ? projectId : undefined)
      setGoal(''); setSelected(await getTask(task.id)); await refresh()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not create task.') }
    finally { setBusy(false) }
  }
  async function act(action: 'pause' | 'resume' | 'cancel') {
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
  const pending = selected?.approvals.find(item => item.status === 'pending')
  const testRuns = selected?.events.filter(item => item.kind === 'tool_result' && item.detail.tool === 'run_tests') ?? []
  const inspectedFiles = Array.from(new Set((selected?.events ?? []).flatMap(item => {
    if (item.kind !== 'tool_result') return []
    if (item.detail.tool === 'read_project_file') return [String((item.detail.result as { path?: string } | undefined)?.path ?? '')]
    if (item.detail.tool === 'inspect_project') return Object.keys((item.detail.result as { config_and_relevant_files?: Record<string, string> } | undefined)?.config_and_relevant_files ?? {})
    return []
  }).filter(Boolean)))
  return <div className="task-page"><div className="task-hero"><div><p className="eyebrow">CADO AT WORK</p><h1>{heading[mode]}</h1><p>{subtitle[mode]}</p></div><div className="task-hero-icon">{mode === 'coding' ? <Code2 size={30}/> : mode === 'research' ? <Search size={30}/> : <Sparkles size={30}/>}</div></div>
    {error && <div className="error-banner" role="alert"><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss"><X size={16}/></button></div>}
    {mode === 'coding' && <section className="task-panel project-panel"><div className="task-section-title"><h2>Approved projects</h2><span>Only folders you add here can be inspected.</span></div><div className="project-register"><input value={projectPath} onChange={event => setProjectPath(event.target.value)} placeholder="/Users/you/Desktop/my-project" aria-label="Project folder path"/><button onClick={() => void addProject()}><Plus size={16}/> Add folder</button></div><div className="project-select"><select value={projectId} onChange={event => { setProjectId(event.target.value); setInspection(null) }} aria-label="Select project"><option value="">Select a project</option>{projects.map(item => <option value={item.id} key={item.id}>{item.name} — {item.path}</option>)}</select><button onClick={() => void inspect()} disabled={!projectId}><FolderOpen size={16}/> Inspect</button><button onClick={() => void remove()} disabled={!projectId} aria-label="Remove selected project"><Trash2 size={16}/></button></div>{inspection && <div className="project-inspection"><strong>{inspection.name}</strong><p>{inspection.files.length} accessible files · {Object.entries(inspection.languages).map(([ext, count]) => `${ext} ${count}`).join(', ') || 'No detected source extensions'}</p><p>Git: {inspection.git.branch || 'Unavailable'} {inspection.git.status && `· ${inspection.git.status.trim().split('\n').length} changed paths`}</p><details><summary>Files and configuration</summary><pre>{inspection.files.join('\n')}</pre>{Object.entries(inspection.config_and_relevant_files).map(([name, content]) => <details key={name}><summary>{name}</summary><pre>{content}</pre></details>)}</details></div>}</section>}
    <section className="task-panel task-create"><div className="task-section-title"><h2>Start a {mode === 'all' ? 'task' : mode === 'research' ? 'research task' : 'coding task'}</h2><span>Real work appears in the timeline below.</span></div>{mode === 'all' && <select value={kind} onChange={event => setKind(event.target.value as AgentTask['kind'])} aria-label="Task type"><option value="general">General</option><option value="research">Research</option><option value="coding">Coding</option></select>}{mode === 'all' && kind === 'coding' && <select value={projectId} onChange={event => setProjectId(event.target.value)} aria-label="Select project"><option value="">Select a project</option>{projects.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}</select>}<div className="task-input"><textarea value={goal} onChange={event => setGoal(event.target.value)} placeholder={sample[mode]} rows={3} aria-label="Task goal" maxLength={4000}/><button onClick={() => void submit()} disabled={!goal.trim() || busy}>{busy ? 'Starting…' : 'Start task'}<ArrowRight size={17}/></button></div></section>
    <div className="task-columns"><section className="task-panel task-list"><div className="task-section-title"><h2>{mode === 'research' ? 'Research tasks' : mode === 'coding' ? 'Coding tasks' : 'All tasks'}</h2><span>{tasks.length}</span></div>{tasks.length === 0 ? <div className="task-empty"><Clock3 size={25}/><p>No tasks yet. Start with a goal above.</p></div> : tasks.map(item => <button key={item.id} className={`task-list-item ${selected?.id === item.id ? 'selected' : ''}`} onClick={() => void getTask(item.id).then(setSelected).catch(() => setError('Could not load task.'))}><span className={`task-status-dot ${item.status}`}/><span><strong>{item.goal}</strong><small>{item.kind} · {item.status.replace('_', ' ')}</small></span><ArrowRight size={15}/></button>)}</section>
    <section className="task-panel task-detail">{!selected ? <div className="task-empty"><BookOpen size={26}/><p>Select a task to see its actual work.</p></div> : <><div className="detail-top"><div><span className={`task-state ${selected.status}`}>{selected.status.replace('_', ' ')}</span><h2>{selected.goal}</h2></div><div className="detail-actions">{['running', 'planning', 'pending'].includes(selected.status) && <button onClick={() => void act('pause')} title="Pause"><Pause size={16}/></button>}{selected.status === 'paused' && <button onClick={() => void act('resume')} title="Resume"><Play size={16}/></button>}{!['completed', 'failed', 'cancelled'].includes(selected.status) && <button onClick={() => void act('cancel')} title="Cancel"><Square size={16}/></button>}</div></div>{selected.current_step && <p className="current-step"><Sparkles size={15}/>{selected.current_step}</p>}{pending && <div className="approval-box"><div><ShieldCheck size={19}/><strong>Approval needed</strong></div><p>Cado wants to run <b>{pending.tool_name}</b>. Review the action and any diff below.</p><pre>{JSON.stringify(pending.arguments, null, 2)}</pre><div><button onClick={() => void decide(pending.id, false)}>Reject</button><button onClick={() => void decide(pending.id, true)}>Approve action</button></div></div>}{selected.plan.length > 0 && <div className="detail-section"><h3>Plan</h3><ol>{selected.plan.map((step, index) => <li key={index}>{step}</li>)}</ol></div>}{selected.error && <div className="detail-error">{selected.error}</div>}{selected.result && <div className="detail-result"><Check size={17}/><span>{selected.result}</span></div>}{selected.changes.length > 0 && <div className="detail-section"><h3>Code review</h3>{selected.changes.map(change => <details key={change.id} open={change.status === 'proposed'}><summary>{change.status} · proposed diff</summary><pre className="diff-view">{change.diff}</pre></details>)}</div>}{inspectedFiles.length > 0 && <div className="detail-section"><h3>Files inspected</h3><div className="inspected-files">{inspectedFiles.map(name => <span key={name}>{name}</span>)}</div></div>}{testRuns.length > 0 && <div className="detail-section"><h3>Test results</h3>{testRuns.map(run => { const result = run.detail.result as { command?: string; passed?: boolean; timed_out?: boolean; output?: string } | undefined; return <details key={run.id} open={!result?.passed}><summary>{result?.passed ? 'Passed' : result?.timed_out ? 'Timed out' : 'Failed'} · {result?.command ?? 'pytest'}</summary><pre className="test-output">{result?.output ?? 'No output captured'}</pre></details> })}</div>}{selected.sources.length > 0 && <div className="detail-section"><h3>Sources collected</h3>{selected.sources.map(source => <div className="source-item" key={source.url}><a href={source.url} target="_blank" rel="noreferrer">{source.title || source.url}</a><small>{source.retrieved_at} · {source.content ? 'Page read' : 'Search result only'}</small><p>{source.snippet}</p></div>)}</div>}{selected.documents.length > 0 && <div className="detail-section"><h3>Reports</h3>{selected.documents.map(doc => <button className="document-row" key={doc.id} onClick={() => void openDocument(doc.id)}><FileText size={17}/>{doc.name}<ArrowRight size={15}/></button>)}</div>}{selected.events.length > 0 && <div className="detail-section"><h3>Activity</h3><div className="task-timeline">{selected.events.map(event => <div key={event.id}><i/><span><strong>{event.summary}</strong><small>{new Date(event.created_at).toLocaleString()}</small></span></div>)}</div></div>}</>}</section></div>
    {mode === 'research' && documents.length > 0 && <section className="task-panel all-documents"><div className="task-section-title"><h2>Saved reports</h2><span>{documents.length}</span></div>{documents.map(doc => <button className="document-row" key={doc.id} onClick={() => void openDocument(doc.id)}><FileText size={17}/>{doc.name}<ArrowRight size={15}/></button>)}</section>}
    {preview && <div className="document-modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) setPreview(null) }}><div className="document-modal" role="dialog" aria-modal="true" aria-label={preview.name}><div><h2>{preview.name}</h2><button onClick={() => setPreview(null)} aria-label="Close"><X size={20}/></button></div><small>{preview.path}</small><pre>{preview.content}</pre></div></div>}
  </div>
}
