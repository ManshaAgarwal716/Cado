import { useEffect, useRef, useState } from 'react'
import { ArrowRight, Bell, BookOpen, Check, CircleHelp, Compass, FolderOpen, Home, Menu, MessageCircle, Plus, Search, Send, Settings, ShieldCheck, Sparkles, Wrench, X, Pencil, Trash2 } from 'lucide-react'
import MacControlPanel from './components/MacControlPanel'
import { detectMacGoal, type MacIntent } from './lib/macGoals'
import ScreenshotOrganizer, { screenshotDestination } from './components/ScreenshotOrganizer'
import Mascot from './components/Mascot'
import MemoryPage from './components/MemoryPage'
import TaskCenter from './components/TaskCenter'
import Planner from './components/Planner'
import DocumentsPage from './components/DocumentsPage'
import SettingsPage from './components/SettingsPage'
import HomeDashboard from './components/HomeDashboard'
import Onboarding from './components/Onboarding'
import ToolsPage from './components/ToolsPage'
import { isNative, nativeAction } from './lib/native'
import VoiceConversation from './components/VoiceConversation'
import { goalKind, personalLocation, needsPersonalFolder } from './lib/goalRouting'
import VoiceControls from './components/VoiceControls'
import { createTask, deleteConversation, getProfile, type WorkingProfile, getConversation, getHealth, getOverview, getSettings, listConversations, listNotifications, markNotificationSeen, listProposals, streamMessage, renameConversation, type ChatMessage, type ChatUsage, type ConversationSummary, type Overview, type AppSettings, type Notice } from './lib/api'

const nav = [
  { label: 'Home', icon: Home }, { label: 'Chat', icon: MessageCircle },
  { label: 'Tasks', icon: Check }, { label: 'Research', icon: Compass }, { label: 'Projects', icon: FolderOpen }, { label: 'Documents', icon: FolderOpen }, { label: 'Memory', icon: BookOpen },
  { label: 'Tools', icon: Wrench }, { label: 'Settings', icon: Settings },
]

export default function App() {
  const [section, setSection] = useState('Home')
  const [profile, setProfile] = useState<WorkingProfile | null>(null)
  const [showSetup, setShowSetup] = useState(false)
  const [taskGoal, setTaskGoal] = useState('')
  const [activeTaskId, setActiveTaskId] = useState<string | undefined>()
  const [settingsSection, setSettingsSection] = useState<'General' | 'Working profile' | 'AI & providers' | 'About & diagnostics'>('General')
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [macIntent, setMacIntent] = useState<MacIntent | null>(null)
  const [organize, setOrganize] = useState<string | null>(null)
  const [voiceMode, setVoiceMode] = useState(false)
  const [chatUsage, setChatUsage] = useState<ChatUsage | null>(null)
  const [draft, setDraft] = useState('')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [connection, setConnection] = useState<'checking' | 'online' | 'offline'>('checking')
  const [menuOpen, setMenuOpen] = useState(false)
  const [pendingMemories, setPendingMemories] = useState(0)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [preferences, setPreferences] = useState<AppSettings | null>(null)
  const [notices, setNotices] = useState<Notice[]>([])
  const [showNotices, setShowNotices] = useState(false)
  const bottom = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const request = useRef<AbortController | null>(null)

  async function refreshList(query = search) {
    try { setConversations(await listConversations(query)); setConnection('online') }
    catch { setConnection('offline') }
  }

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    if (params.has('prompt')) { setDraft(params.get('prompt') ?? ''); setSection('Chat') }
    if (params.has('tasks') || params.has('task')) setSection('Tasks')
    if (params.has('voice')) { setSection('Chat'); setVoiceMode(true) }
    void getHealth().then(() => setConnection('online')).catch(() => setConnection('offline'))
    void listConversations().then(setConversations).catch(() => setConnection('offline'))
    void listProposals().then(items => setPendingMemories(items.length)).catch(() => {})
    void getOverview().then(setOverview).catch(() => {})
    void getSettings().then(setPreferences).catch(() => {})
    void getProfile().then(value => { if (typeof value?.onboarded === 'boolean') { setProfile(value); setShowSetup(!value.onboarded) } }).catch(() => {})
    const pollNotices = () => { void listNotifications().then(setNotices).catch(() => {}); void getOverview().then(setOverview).catch(() => {}); void getSettings().then(setPreferences).catch(() => {}); void getHealth().then(() => setConnection('online')).catch(() => setConnection('offline')) }
    pollNotices()
    const noticeTimer = window.setInterval(pollNotices, 10000)
    return () => window.clearInterval(noticeTimer)
  }, [])
  useEffect(() => {
    const timer = window.setTimeout(() => void refreshList(search), 250)
    return () => window.clearTimeout(timer)
  }, [search])
  useEffect(() => { if (connection === 'online' && !profile) void getProfile().then(value => { if (typeof value?.onboarded === 'boolean') { setProfile(value); setShowSetup(!value.onboarded) } }).catch(() => {}) }, [connection, profile])
  useEffect(() => { document.querySelector('.main-panel')?.scrollTo?.(0, 0) }, [section])
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, busy, error])

  function newChat() {
    if (busy) return
    setConversationId(null); setMessages([]); setChatUsage(null); setDraft(''); setError(''); setSection('Chat'); setMenuOpen(false)
    window.setTimeout(() => input.current?.focus(), 0)
  }

  async function openConversation(id: string) {
    if (busy) return
    setError(''); setSection('Chat'); setMenuOpen(false)
    try {
      const conversation = await getConversation(id)
      setConversationId(id); setMessages(conversation.messages); setChatUsage(null)
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load conversation.') }
  }

  async function submit(value = draft, targetId = section === 'Home' ? null : conversationId, fromVoice = false) {
    const message = value.trim()
    if (!message || busy) return
    const nativeGoal = detectMacGoal(message)
    if (nativeGoal) { setMacIntent(nativeGoal); return }
    const destination = screenshotDestination(message)
    if (destination) { setOrganize(destination); return }
    setSection('Chat'); setMenuOpen(false); setDraft(''); setError(''); setChatUsage(null); setBusy(true)
    const before = targetId ? messages : []
    setMessages([...before, { role: 'user', content: message }])
    const controller = new AbortController()
    request.current = controller
    try {
      const saved = await streamMessage(message, targetId ?? undefined, text => {
        setMessages(previous => {
          const last = previous.at(-1)
          if (last?.role === 'assistant') return [...previous.slice(0, -1), { role: 'assistant', content: last.content + text }]
          return [...previous, { role: 'assistant', content: text }]
        })
      }, controller.signal)
      setConversationId(saved.id)
      setMessages(saved.messages); setChatUsage(saved.usage ?? null)
      await refreshList()
      void getOverview().then(setOverview).catch(() => {})
      void listProposals().then(items => setPendingMemories(items.length)).catch(() => {})
      return saved.messages.at(-1)?.content
    } catch (cause) {
      setDraft(message)
      setMessages(before)
      const detail = cause instanceof DOMException && cause.name === 'AbortError' ? 'Generation stopped. Your message was not saved.' : cause instanceof Error ? cause.message : 'Something went wrong. Please try again.'
      setError(detail)
      if (fromVoice) throw new Error(detail)
    } finally { request.current = null; setBusy(false); input.current?.focus() }
  }

  async function voiceRequest(text: string, work: boolean): Promise<string | undefined> {
    const nativeGoal = detectMacGoal(text)
    if (nativeGoal) {
      setVoiceMode(false); setMacIntent(nativeGoal)
      return 'Review the selected Mac application to run this action.'
    }
    const kind = goalKind(text)
    const action = work || (!/^(how|why|what|can you explain|tell me about)\b/i.test(text)
      && (kind !== 'general' || personalLocation(text) || needsPersonalFolder(text) || /^(?:please )?(?:remind me|add (?:a )?(?:task|todo)|schedule a reminder)/i.test(text)))
    if (!action) return submit(text, section === 'Home' ? null : conversationId, true)
    const screenshot = screenshotDestination(text)
    if (screenshot) { setVoiceMode(false); setOrganize(screenshot); return 'Review the screenshot move in Cado.' }
    if (personalLocation(text) || needsPersonalFolder(text) || kind === 'coding') {
      setVoiceMode(false); setTaskGoal(text); setActiveTaskId(undefined); setSection(kind === 'coding' ? 'Projects' : 'Tasks')
      return 'Review the workspace permission in Cado to start this goal.'
    }
    const task = await createTask(text, kind, undefined, 2, crypto.randomUUID())
    setActiveTaskId(task.id); setTaskGoal(''); void getOverview().then(setOverview).catch(() => {})
    return 'Your task is queued. Open Task Center for live progress and any approvals.'
  }

  async function rename(id: string, current: string) {
    if (busy) return
    const title = window.prompt('Rename conversation', current)?.trim()
    if (!title || title === current) return
    try { await renameConversation(id, title); await refreshList() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not rename conversation.') }
  }

  async function remove(id: string, title: string) {
    if (busy) return
    if (!window.confirm(`Delete “${title}” and its messages? This cannot be undone.`)) return
    try {
      await deleteConversation(id)
      if (conversationId === id) { setConversationId(null); setMessages([]); setSection('Home') }
      await refreshList()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not delete conversation.') }
  }

  const isChat = section === 'Chat'
  function navigate(next: string) { if (next === 'Settings') setSettingsSection('General'); if (next === 'AI & providers') { setSettingsSection('AI & providers'); next = 'Settings' } if (next === 'Planner') { next = 'Tasks'; window.setTimeout(() => document.querySelector('.personal-planner')?.scrollIntoView({block:'start'}), 100) } setSection(next); setMenuOpen(false); setError(''); if (next !== 'Tasks') { setTaskGoal(''); setActiveTaskId(undefined) } }
  function viewTask(id: string) { setActiveTaskId(id); setTaskGoal(''); setSection('Tasks') }
  if (showSetup && profile) return <Onboarding initial={profile} onFinish={value => { setProfile(value); setShowSetup(false); setSection('Home'); void getSettings().then(value => { setPreferences(value); if (value.companion_visible && isNative()) nativeAction('show_companion') }).catch(() => {}); void getOverview().then(setOverview).catch(() => {}) }}/>
  return <div className="app-shell">
    {menuOpen && <button className="menu-backdrop" aria-label="Close menu" onClick={() => setMenuOpen(false)} />}
    <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
      <div className="brand"><div className="brand-mark"><Mascot size="small" /></div><div><strong>cado<span className="brand-dot">.</span></strong><small>YOUR AI COMPANION</small></div></div>
      <div className="sidebar-label">WORKSPACE</div>
      <nav aria-label="Main navigation">{nav.map(({ label, icon: Icon }) => <button key={label} className={`nav-item ${section === label ? 'active' : ''}`} onClick={() => navigate(label)}><Icon size={19} strokeWidth={1.9}/><span>{label}</span>{label === 'Memory' && pendingMemories > 0 && <span className="pending-count">{pendingMemories}</span>}</button>)}</nav>
      <div className="history-head"><span>CONVERSATIONS</span><button onClick={newChat} aria-label="New chat"><Plus size={17}/></button></div>
      <label className="history-search"><Search size={15}/><input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search history" aria-label="Search conversations" /></label>
      <div className="history-list">{conversations.length === 0 ? <p className="history-empty">{search ? 'No matching conversations' : 'Your conversations will appear here.'}</p> : conversations.map(item => <div className={`history-row ${conversationId === item.id ? 'selected' : ''}`} key={item.id}><button className="history-title" onClick={() => void openConversation(item.id)} title={item.title}>{item.title}</button><button onClick={() => void rename(item.id, item.title)} aria-label={`Rename ${item.title}`} title="Rename"><Pencil size={13}/></button><button onClick={() => void remove(item.id, item.title)} aria-label={`Delete ${item.title}`} title="Delete"><Trash2 size={13}/></button></div>)}</div>
      <div className="sidebar-bottom"><div className="sidebar-card"><div className="sidebar-card-icon"><Sparkles size={17}/></div><strong>A little help, any time.</strong><p>Big ideas or tiny questions, Cado’s here for both.</p><button onClick={newChat}>Start chatting <ArrowRight size={15}/></button></div><div className="sidebar-footer"><span className={`status-dot ${connection}`}/>{connection === 'online' ? 'Backend connected' : connection === 'checking' ? 'Connecting…' : 'Backend offline'}</div></div>
    </aside>

    <main className="main-panel">
      <header className="topbar"><button className="mobile-menu icon-button" onClick={() => setMenuOpen(true)} aria-label="Open menu"><Menu size={21}/></button><div className="breadcrumb">Your space <span>/</span> <strong>{section}</strong></div><div className="topbar-right">{overview && <button className="task-status-chip" title={`${overview.pending_approvals} approvals · ${overview.active_agent_tasks.length} active tasks`} aria-label="Open active task status" onClick={() => { const pending = overview.active_agent_tasks.find(task => ['awaiting_approval','awaiting_input'].includes(task.status)); if (pending) viewTask(pending.id); else navigate('Tasks') }}><Sparkles size={15}/><span>{overview.pending_approvals ? `Review ${overview.pending_approvals}` : overview.active_agent_tasks.length ? `${overview.active_agent_tasks.length} active` : 'Idle'}</span></button>}{isNative() && <button className="companion-toggle" onClick={() => nativeAction('show_companion')} title="Show floating companion">🥑 Companion</button>}<button className="icon-button notice-trigger" aria-label="Notifications" onClick={() => setShowNotices(!showNotices)}><Bell size={19}/>{notices.some(item => !item.seen_at) && <i/>}</button><span className="private-badge"><ShieldCheck size={15}/> Stored locally</span><button className="icon-button" aria-label="Help" onClick={() => { setSettingsSection('About & diagnostics'); setSection('Settings') }}><CircleHelp size={20}/></button><button className="profile" aria-label="Working profile" onClick={() => { setSettingsSection('Working profile'); setSection('Settings') }}>{profile?.name?.charAt(0).toUpperCase() || 'Y'}</button></div></header>
      {showNotices && <div className="notice-panel"><h3>Notifications</h3>{notices.length === 0 ? <p>All caught up.</p> : notices.map(item => <button key={item.id} onClick={() => { void markNotificationSeen(item.id).then(() => listNotifications().then(setNotices)); setShowNotices(false); if (item.task_id) viewTask(item.task_id) }}><strong>{item.title}</strong><small>{item.body}</small></button>)}</div>}
      {section === 'Memory' ? <MemoryPage onPendingChange={setPendingMemories} /> : section === 'Settings' ? <SettingsPage key={settingsSection} profile={profile} onProfile={setProfile} onSettings={setPreferences} onNavigate={navigate} onSetup={profile ? () => setShowSetup(true) : undefined} initialSection={settingsSection} /> : section === 'Tasks' ? <div className='workspace-stack'><TaskCenter mode='all' initialGoal={taskGoal} taskId={activeTaskId} preferences={preferences} profile={profile}/><Planner/></div> : section === 'Documents' ? <DocumentsPage /> : section === 'Research' || section === 'Projects' ? <TaskCenter key={section} mode={section === 'Research' ? 'research' : 'coding'} initialGoal={taskGoal} preferences={preferences} profile={profile}/> : section === 'Tools' ? <ToolsPage onNavigate={navigate}/> : isChat ? <div className="chat-view"><div className="chat-heading"><div><p className="eyebrow">A SPACE TO THINK OUT LOUD</p><h1>{conversations.find(item => item.id === conversationId)?.title ?? 'Chat with Cado'}</h1><p>{connection === 'online' ? 'Connected to your local Cado backend' : 'Check your backend connection'}</p>{chatUsage && <p className="chat-usage" title="Tokens measure model input and output. The list-price estimate is informational and does not indicate a charge or provider credit balance.">Last reply · {chatUsage.total_tokens.toLocaleString()} {chatUsage.usage_reported ? 'reported tokens' : 'reserved tokens'}{chatUsage.fallback_used && ' · backup model used'}{chatUsage.estimated_cost_usd != null ? ` · list-price estimate $${Number(chatUsage.estimated_cost_usd).toFixed(4)}` : ''}</p>}</div><div className="chat-handoffs"><button onClick={() => setSection('Research')}><Compass size={16}/> Research task</button><button onClick={() => setSection('Projects')}><FolderOpen size={16}/> Coding project</button><button className="new-chat" onClick={newChat}><Plus size={17}/> New chat</button></div></div><div className="messages" aria-live="polite">{messages.length === 0 && <div className="chat-empty"><Mascot size="medium"/><h2>What’s on your mind?</h2><p>Start with a question, a thought, or a big messy idea.</p></div>}{messages.map((message, index) => <div key={index} className={`message-row ${message.role}`}>{message.role === 'assistant' && <div className="message-avatar"><Mascot size="small"/></div>}<div><div className="message-name">{message.role === 'assistant' ? 'Cado' : 'You'}</div><div className="message-bubble">{message.content}</div>{message.role === 'assistant' && !(busy && index === messages.length - 1) && <VoiceControls response={message.content} outputOnly onTranscript={() => {}} busy={false} outputEnabled={preferences?.voice_output_enabled !== false} rate={preferences?.voice_rate} voiceName={preferences?.voice_name}/>}</div></div>)}{busy && messages.at(-1)?.role !== 'assistant' && <div className="message-row assistant"><div className="message-avatar"><Mascot size="small"/></div><div><div className="message-name">Cado</div><div className="message-bubble thinking" aria-label="Cado is thinking"><span/><span/><span/></div></div></div>}{error && <div className="error-banner" role="alert"><span>{error}</span><button aria-label="Dismiss error" onClick={() => setError('')}><X size={16}/></button></div>}<div ref={bottom}/></div></div> : <HomeDashboard profile={profile} overview={overview} settings={preferences} connection={connection} conversations={conversations} onNavigate={navigate} onGoal={goal => { const mac = detectMacGoal(goal); if (mac) { setMacIntent(mac); return } setTaskGoal(goal); setActiveTaskId(undefined); setSection('Tasks') }} onTask={viewTask} onConversation={id => void openConversation(id)}/>}

      {voiceMode && <VoiceConversation onSend={voiceRequest} onExit={() => setVoiceMode(false)} onAbort={() => request.current?.abort()} inputEnabled={preferences?.voice_input_enabled !== false} outputEnabled={preferences?.voice_output_enabled !== false} defaultHandsFree={preferences?.voice_hands_free} rate={preferences?.voice_rate} voiceName={preferences?.voice_name}/>}
      {macIntent && <div className="organizer-overlay"><MacControlPanel intent={macIntent} onClose={() => setMacIntent(null)} onQueued={task => { setMacIntent(null); setDraft(''); viewTask(task.id) }}/></div>}
      {organize && (section === 'Home' || section === 'Chat') && <div className="organizer-overlay"><ScreenshotOrganizer destination={organize} onClose={() => setOrganize(null)} onQueued={task => { setOrganize(null); setDraft(''); viewTask(task.id) }}/></div>}
      {(section === 'Home' || section === 'Chat') && <div className={`composer-wrap ${isChat ? 'composer-chat' : ''}`}><form className="composer" onSubmit={event => { event.preventDefault(); void submit() }}><textarea ref={input} value={draft} onChange={event => setDraft(event.target.value)} onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void submit() } }} placeholder="Ask Cado anything..." aria-label="Message Cado" rows={1} maxLength={10000}/>{!voiceMode && <VoiceControls response={messages.at(-1)?.role === 'assistant' && !busy ? messages.at(-1)?.content ?? '' : ''} onTranscript={text => setDraft(text)} busy={busy} rate={preferences?.voice_rate} voiceName={preferences?.voice_name} autoSpeak={!voiceMode && !!chatUsage && preferences?.voice_auto_speak} inputEnabled={preferences?.voice_input_enabled !== false && !voiceMode} outputEnabled={preferences?.voice_output_enabled !== false} showOutput={false} onVoiceMode={() => setVoiceMode(true)}/>}{busy ? <button type="button" onClick={() => request.current?.abort()} aria-label="Stop generation"><X size={18}/></button> : <button type="submit" disabled={!draft.trim()} aria-label="Send message"><Send size={18}/></button>}</form><div className="composer-hint"><span>Chat uses the AI engine for replies. <button type="button" className="inline-action" disabled={!draft.trim() || busy} onClick={() => { const nativeGoal = detectMacGoal(draft); if (nativeGoal) { setMacIntent(nativeGoal); return } const destination = screenshotDestination(draft); if (destination) setOrganize(destination); else { setTaskGoal(draft.trim()); setActiveTaskId(undefined); setSection('Tasks') } }}>Run as task</button></span><span>Enter to send · Shift + Enter for new line</span></div></div>}
    </main>
  </div>
}
