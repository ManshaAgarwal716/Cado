import { useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpen, Check, CircleHelp, Clock3, Compass, FolderOpen, Home, Menu, MessageCircle, Plus, Search, Send, Settings, ShieldCheck, Sparkles, Wrench, X, Pencil, Trash2 } from 'lucide-react'
import Mascot from './components/Mascot'
import MemoryPage from './components/MemoryPage'
import TaskCenter from './components/TaskCenter'
import { deleteConversation, getConversation, getHealth, listConversations, listProposals, postMessage, renameConversation, type ChatMessage, type ConversationSummary } from './lib/api'

const nav = [
  { label: 'Home', icon: Home }, { label: 'Chat', icon: MessageCircle },
  { label: 'Tasks', icon: Check }, { label: 'Research', icon: Compass }, { label: 'Projects', icon: FolderOpen }, { label: 'Memory', icon: BookOpen },
  { label: 'Tools', icon: Wrench }, { label: 'Settings', icon: Settings },
]
const actions = [
  { title: 'Research a topic', caption: 'Explore an idea together', icon: Compass, prompt: 'Help me research a topic. Ask what I want to learn, then help structure my research. Be clear that you cannot search the live web yet.' },
  { title: 'Plan my day', caption: 'Make room for what matters', icon: Clock3, prompt: 'Help me plan my day. Ask about my priorities and time available first.' },
  { title: 'Help with a project', caption: 'Turn a thought into a plan', icon: Sparkles, prompt: 'Help me with a project. Ask what I am building and where I am stuck.' },
]

export default function App() {
  const [section, setSection] = useState('Home')
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [draft, setDraft] = useState('')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [connection, setConnection] = useState<'checking' | 'online' | 'offline'>('checking')
  const [menuOpen, setMenuOpen] = useState(false)
  const [pendingMemories, setPendingMemories] = useState(0)
  const bottom = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)

  async function refreshList(query = search) {
    try { setConversations(await listConversations(query)); setConnection('online') }
    catch { setConnection('offline') }
  }

  useEffect(() => {
    void getHealth().then(() => setConnection('online')).catch(() => setConnection('offline'))
    void listConversations().then(setConversations).catch(() => setConnection('offline'))
    void listProposals().then(items => setPendingMemories(items.length)).catch(() => {})
  }, [])
  useEffect(() => {
    const timer = window.setTimeout(() => void refreshList(search), 250)
    return () => window.clearTimeout(timer)
  }, [search])
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, busy, error])

  function newChat() {
    if (busy) return
    setConversationId(null); setMessages([]); setDraft(''); setError(''); setSection('Chat'); setMenuOpen(false)
    window.setTimeout(() => input.current?.focus(), 0)
  }

  async function openConversation(id: string) {
    if (busy) return
    setError(''); setSection('Chat'); setMenuOpen(false)
    try {
      const conversation = await getConversation(id)
      setConversationId(id); setMessages(conversation.messages)
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load conversation.') }
  }

  async function submit(value = draft, targetId = section === 'Home' ? null : conversationId) {
    const message = value.trim()
    if (!message || busy) return
    setSection('Chat'); setMenuOpen(false); setDraft(''); setError(''); setBusy(true)
    setMessages(previous => [...previous, { role: 'user', content: message }])
    try {
      const saved = await postMessage(message, targetId ?? undefined)
      setConversationId(saved.id)
      setMessages(saved.messages)
      await refreshList()
      void listProposals().then(items => setPendingMemories(items.length)).catch(() => {})
    } catch (cause) {
      setDraft(message)
      setMessages(previous => previous.slice(0, -1))
      setError(cause instanceof Error ? cause.message : 'Something went wrong. Please try again.')
    } finally { setBusy(false); input.current?.focus() }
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
  const recent = conversations.slice(0, 3)
  return <div className="app-shell">
    {menuOpen && <button className="menu-backdrop" aria-label="Close menu" onClick={() => setMenuOpen(false)} />}
    <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
      <div className="brand"><div className="brand-mark"><Mascot size="small" /></div><div><strong>cado<span className="brand-dot">.</span></strong><small>YOUR AI COMPANION</small></div></div>
      <div className="sidebar-label">WORKSPACE</div>
      <nav aria-label="Main navigation">{nav.map(({ label, icon: Icon }) => <button key={label} className={`nav-item ${section === label ? 'active' : ''}`} onClick={() => { setSection(label); setMenuOpen(false) }}><Icon size={19} strokeWidth={1.9}/><span>{label}</span>{label === 'Memory' && pendingMemories > 0 && <span className="pending-count">{pendingMemories}</span>}</button>)}</nav>
      <div className="history-head"><span>CONVERSATIONS</span><button onClick={newChat} aria-label="New chat"><Plus size={17}/></button></div>
      <label className="history-search"><Search size={15}/><input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search history" aria-label="Search conversations" /></label>
      <div className="history-list">{conversations.length === 0 ? <p className="history-empty">{search ? 'No matching conversations' : 'Your conversations will appear here.'}</p> : conversations.map(item => <div className={`history-row ${conversationId === item.id ? 'selected' : ''}`} key={item.id}><button className="history-title" onClick={() => void openConversation(item.id)} title={item.title}>{item.title}</button><button onClick={() => void rename(item.id, item.title)} aria-label={`Rename ${item.title}`} title="Rename"><Pencil size={13}/></button><button onClick={() => void remove(item.id, item.title)} aria-label={`Delete ${item.title}`} title="Delete"><Trash2 size={13}/></button></div>)}</div>
      <div className="sidebar-bottom"><div className="sidebar-card"><div className="sidebar-card-icon"><Sparkles size={17}/></div><strong>A little help, any time.</strong><p>Big ideas or tiny questions, Cado’s here for both.</p><button onClick={newChat}>Start chatting <ArrowRight size={15}/></button></div><div className="sidebar-footer"><span className={`status-dot ${connection}`}/>{connection === 'online' ? 'Backend connected' : connection === 'checking' ? 'Connecting…' : 'Backend offline'}<span className="version">v0.5</span></div></div>
    </aside>

    <main className="main-panel">
      <header className="topbar"><button className="mobile-menu icon-button" onClick={() => setMenuOpen(true)} aria-label="Open menu"><Menu size={21}/></button><div className="breadcrumb">Your space <span>/</span> <strong>{section}</strong></div><div className="topbar-right"><span className="private-badge"><ShieldCheck size={15}/> Stored locally</span><button className="icon-button" aria-label="Help" onClick={() => setSection('Settings')}><CircleHelp size={20}/></button><div className="profile">Y</div></div></header>
      {section === 'Memory' ? <MemoryPage onPendingChange={setPendingMemories} /> : section === 'Tasks' || section === 'Research' || section === 'Projects' ? <TaskCenter mode={section === 'Research' ? 'research' : section === 'Projects' ? 'coding' : 'all'} /> : section !== 'Home' && section !== 'Chat' ? <div className="coming-soon"><div className="coming-icon"><Sparkles size={24}/></div><p className="eyebrow">ON THE ROADMAP</p><h1>{section} is growing</h1><p>Cado is being built one useful feature at a time. Chat and saved conversations work today.</p><button onClick={newChat}>Chat with Cado <ArrowRight size={17}/></button></div> : isChat ? <div className="chat-view"><div className="chat-heading"><div><p className="eyebrow">A SPACE TO THINK OUT LOUD</p><h1>{conversations.find(item => item.id === conversationId)?.title ?? 'Chat with Cado'}</h1><p>{connection === 'online' ? 'Connected to your local Cado backend' : 'Check your backend connection'}</p></div><button className="new-chat" onClick={newChat}><Plus size={17}/> New chat</button></div><div className="messages" aria-live="polite">{messages.length === 0 && <div className="chat-empty"><Mascot size="medium"/><h2>What’s on your mind?</h2><p>Start with a question, a thought, or a big messy idea.</p></div>}{messages.map((message, index) => <div key={index} className={`message-row ${message.role}`}>{message.role === 'assistant' && <div className="message-avatar"><Mascot size="small"/></div>}<div><div className="message-name">{message.role === 'assistant' ? 'Cado' : 'You'}</div><div className="message-bubble">{message.content}</div></div></div>)}{busy && <div className="message-row assistant"><div className="message-avatar"><Mascot size="small"/></div><div><div className="message-name">Cado</div><div className="message-bubble thinking" aria-label="Cado is thinking"><span/><span/><span/></div></div></div>}{error && <div className="error-banner" role="alert"><span>{error}</span><button aria-label="Dismiss error" onClick={() => setError('')}><X size={16}/></button></div>}<div ref={bottom}/></div></div> : <div className="home-view"><div className="welcome"><div className="welcome-copy"><div className="hello-pill"><span className="pill-sparkle">✦</span> YOUR LITTLE SIDEKICK IS HERE</div><h1>A fresh start,<br/><em>together.</em></h1><p>Good ideas begin with a conversation. Tell me what’s on your mind, and we’ll take it from there.</p><button className="welcome-button" onClick={newChat}>Let’s chat <ArrowRight size={18}/></button></div><div className="hero-art"><div className="hero-orbit orbit-one"/><div className="hero-orbit orbit-two"/><div className="floating-sparkle sparkle-one">✦</div><div className="floating-sparkle sparkle-two">✳</div><Mascot size="large"/><div className="hello-note">Hey, I’m Cado! <span>✳</span></div></div></div><div className="section-heading"><div><p className="eyebrow">A GOOD PLACE TO BEGIN</p><h2>What can I help with?</h2></div><span>Pick a starting point, or ask anything below.</span></div><div className="action-grid">{actions.map(({ title, caption, icon: Icon, prompt }, i) => <button className={`action-card action-${i}`} key={title} onClick={() => { if (i === 0) setSection('Research'); else void submit(prompt) }}><div className="action-icon"><Icon size={21} strokeWidth={1.8}/></div><div><strong>{title}</strong><p>{caption}</p></div><ArrowRight className="action-arrow" size={18}/></button>)}</div>{recent.length > 0 && <section className="recent-work"><h2>Pick up where you left off</h2>{recent.map(item => <button key={item.id} onClick={() => void openConversation(item.id)}><MessageCircle size={16}/><span>{item.title}</span><ArrowRight size={15}/></button>)}</section>}<div className="home-footer"><span><span className="footer-flower">✳</span> Little steps. Big things.</span><button onClick={newChat}>Get to know Cado <ArrowRight size={16}/></button></div></div>}
      {(section === 'Home' || section === 'Chat') && <div className={`composer-wrap ${isChat ? 'composer-chat' : ''}`}><form className="composer" onSubmit={event => { event.preventDefault(); void submit() }}><textarea ref={input} value={draft} onChange={event => setDraft(event.target.value)} onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void submit() } }} placeholder="Ask Cado anything..." aria-label="Message Cado" rows={1} maxLength={10000}/><button type="submit" disabled={!draft.trim() || busy} aria-label="Send message"><Send size={18}/></button></form><div className="composer-hint"><span>Messages are saved locally and sent to OpenAI for replies.</span><span>Enter to send · Shift + Enter for new line</span></div></div>}
    </main>
  </div>
}
