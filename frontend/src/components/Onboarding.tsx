import LocalSearchCard from './LocalSearchCard'
import { useEffect, useState } from 'react'
import { ArrowLeft, ArrowRight, CheckCircle2, FolderOpen, ShieldCheck, Sparkles } from 'lucide-react'
import Mascot from './Mascot'
import ProviderCard from './ProviderCard'
import { ProfileFields } from './ProfileForm'
import { getProviderStatus, getSettings, listProjects, registerProject, saveProfile, type GroqStatus, type ProviderResult, type Project, type WorkingProfile } from '../lib/api'

const steps = ['Welcome', 'Your profile', 'Connect AI', 'Workspace']
export default function Onboarding({ initial, onFinish }: { initial: WorkingProfile; onFinish: (profile: WorkingProfile) => void }) {
  const [step, setStep] = useState(0)
  const [profile, setProfile] = useState(initial)
  const [providers, setProviders] = useState<{groq: GroqStatus; tavily: ProviderResult; searxng?: ProviderResult}>()
  const [root, setRoot] = useState('')
  const [projects, setProjects] = useState<Project[]>([])
  const [path, setPath] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const refresh = () => { void getProviderStatus().then(setProviders).catch(() => setError('Could not read provider status.')) }
  useEffect(() => { refresh(); void getSettings().then(s => setRoot(s.projects_root)).catch(() => {}); void listProjects().then(setProjects).catch(() => {}) }, [])
  async function finish(drop = false) {
    setBusy(true); setError('')
    try { onFinish(await saveProfile({ ...(drop ? initial : profile), onboarded: true })) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not finish setup. Try again.') }
    finally { setBusy(false) }
  }
  async function addProject() {
    if (!path.trim() || !window.confirm(`Authorize Cado to inspect ${path.trim()} and send relevant project text to your configured AI provider? Only register a trusted project. Edits and checks are controlled per task.`)) return
    setBusy(true); setError('')
    try { await registerProject(path.trim()); setProjects(await listProjects()); setPath('') }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not register that folder.') }
    finally { setBusy(false) }
  }
  return <div className="onboarding-shell"><aside className="onboarding-rail"><div className="onboarding-brand"><Mascot size="small"/><strong>cado.</strong></div><div className="onboarding-illustration"><Mascot size="large"/></div><h2>Let's make this your space.</h2><ol>{steps.map((name, index) => <li key={name} className={index === step ? 'active' : ''}><span>{index < step ? <CheckCircle2 size={18}/> : index + 1}</span>{name}</li>)}</ol><p>Your profile and work stay under your control.</p></aside><main className="onboarding-content"><div className="onboarding-top"><span>Step {step + 1} of {steps.length}</span><button className="text-button" disabled={busy} onClick={() => void finish(true)}>Skip setup</button></div>{step === 0 && <><h1>Meet Cado.</h1><p className="onboarding-lead">Your little companion for serious work. Give Cado a goal and follow the plan, actions, and verified results.</p><div className="onboarding-feature"><Sparkles/><div><h3>From an idea to a result</h3><p>Research public sources, build projects, plan your day, and track unfinished work.</p></div></div><div className="onboarding-feature"><ShieldCheck/><div><h3>You choose the scope</h3><p>Review edits and tests, or authorize routine project work. External submissions and sensitive actions need approval. Trusted checks run with your Mac user permissions.</p></div></div><div className="onboarding-feature"><FolderOpen/><div><h3>Local and transparent</h3><p>Task records, memory and reports are saved locally. Your prompts, relevant saved context, and authorized project excerpts may be sent to Groq for AI decisions. Voice and Mac control use optional macOS permissions. You can inspect evidence, stop work, and change your preferences.</p></div></div></>}{step === 1 && <><h1>Tell me a little about you.</h1><p className="onboarding-lead">Answer what feels useful. You can edit everything later in Working Profile.</p><ProfileFields profile={profile} onChange={setProfile} compact/></>}{step === 2 && <><h1>Connect your AI.</h1><p className="onboarding-lead">Connect your own Groq key for cloud chat and agent decisions. Free-tier requests and tokens are limited by your account. Local SearXNG provides public web search when Docker is available. Optional Tavily keyless access is available. You can continue with setup at any time.</p><ProviderCard provider="groq" status={providers?.groq} onChanged={refresh}/><LocalSearchCard status={providers?.searxng}/><ProviderCard provider="tavily" status={providers?.tavily} onChanged={refresh}/></>}{step === 3 && <><h1>Choose a workspace.</h1><p className="onboarding-lead">You decide which projects Cado can access. Register an existing project folder now, or add one later.</p><section className="setting-card"><h2>Authorized projects</h2><small>Allowed parent folder: {root || 'Loading…'}</small>{projects.length ? projects.map(p => <div className="workspace-item" key={p.id}><FolderOpen size={18}/><div><strong>{p.name}</strong><small>{p.path}</small></div></div>) : <p>No project folders authorized yet.</p>}<label>Absolute project folder path<input value={path} onChange={e => setPath(e.target.value)} placeholder="/Users/you/Projects/my-project"/></label><button className="secondary-button" disabled={busy || !path.trim()} onClick={() => void addProject()}>Authorize folder</button></section><p>When work runs, you can pause or stop it in Task Center. No project scope authorizes publishing or external submissions.</p></>}{error && <p className="error-banner" role="alert">{error}</p>}<div className="onboarding-footer"><button className="secondary-button" disabled={step === 0 || busy} onClick={() => setStep(step - 1)}><ArrowLeft size={16}/> Back</button><button className="primary-button" disabled={busy} onClick={() => step === steps.length - 1 ? void finish() : setStep(step + 1)}>{step === steps.length - 1 ? (busy ? 'Saving…' : 'Open my workspace') : 'Continue'} <ArrowRight size={17}/></button></div></main></div>
}
