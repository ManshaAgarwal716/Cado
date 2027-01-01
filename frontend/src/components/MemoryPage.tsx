import { downloadText } from '../lib/native'
import { useEffect, useState } from 'react'
import { ArrowRight, BookOpen, Check, Pencil, Plus, Search, Sparkles, Trash2, X } from 'lucide-react'
import { approveProposal, exportMemories, clearMemories, createMemory, deleteMemory, listMemories, listProposals, rejectProposal, updateMemory, type Memory, type MemoryCategory, type MemoryInput, type MemoryProposal } from '../lib/api'

const categories: MemoryCategory[] = ['preference', 'personal', 'project', 'goal', 'workflow', 'fact', 'summary']
const blank: MemoryInput = { content: '', category: 'fact', importance: 3, tags: [] }
const date = (value: string) => new Date(value).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })

type Editor = { kind: 'new' } | { kind: 'memory'; id: string } | { kind: 'proposal'; id: string }

export default function MemoryPage({ onPendingChange }: { onPendingChange: (count: number) => void }) {
  const [items, setItems] = useState<Memory[]>([])
  const [proposals, setProposals] = useState<MemoryProposal[]>([])
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')
  const [editor, setEditor] = useState<Editor | null>(null)
  const [form, setForm] = useState<MemoryInput>(blank)
  const [tagsText, setTagsText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function refresh() {
    try {
      const [saved, pending] = await Promise.all([listMemories(query, category), listProposals()])
      setItems(saved); setProposals(pending); onPendingChange(pending.length); setError('')
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load memories.') }
  }
  useEffect(() => { const timer = window.setTimeout(() => void refresh(), 200); return () => window.clearTimeout(timer) }, [query, category])

  function edit(kind: Editor, data: MemoryInput = blank) {
    setEditor(kind); setForm({ ...data }); setTagsText(data.tags.join(', ')); setError('')
  }
  function formData(): MemoryInput {
    return { ...form, content: form.content.trim(), tags: tagsText.split(',').map(tag => tag.trim()).filter(Boolean) }
  }
  async function save() {
    if (!editor || !form.content.trim() || busy) return
    setBusy(true)
    try {
      const data = formData()
      if (editor.kind === 'new') await createMemory(data)
      if (editor.kind === 'memory') await updateMemory(editor.id, data)
      if (editor.kind === 'proposal') await approveProposal(editor.id, data)
      setEditor(null); await refresh()
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not save memory.') }
    finally { setBusy(false) }
  }
  async function remove(item: Memory) {
    if (!window.confirm(`Delete this memory?\n\n${item.content}`)) return
    try { await deleteMemory(item.id); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not delete memory.') }
  }
  async function reject(item: MemoryProposal) {
    try { await rejectProposal(item.id); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not reject proposal.') }
  }
  async function downloadMemories() {
    try { downloadText('cado-memories.json', JSON.stringify(await exportMemories(), null, 2), 'application/json') }
    catch { setError('Could not export memory.') }
  }
  async function clearAll() {
    if (!window.confirm('Delete every saved memory? This cannot be undone. Pending proposals will remain for review.')) return
    try { await clearMemories(); await refresh() }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not clear memories.') }
  }

  return <div className="memory-page">
    <div className="memory-hero"><div><p className="eyebrow">YOUR PERSONAL CONTEXT</p><h1>What Cado remembers</h1><p>Only memories you explicitly save or approve live here. You’re always in control.</p></div><div className="memory-hero-icon"><BookOpen size={32}/><span>✳</span></div></div>
    {error && <div className="error-banner" role="alert"><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss error"><X size={16}/></button></div>}
    {proposals.length > 0 && <section className="proposal-section"><div className="memory-section-head"><div><p className="eyebrow">WAITING FOR YOU</p><h2>Suggested memories <span>{proposals.length}</span></h2></div></div><p className="section-note">Cado noticed these in conversation. They are not saved or sent as memory context unless you approve.</p><div className="proposal-list">{proposals.map(item => <div className="proposal-item" key={item.id}><div className="proposal-star"><Sparkles size={17}/></div><div className="proposal-copy"><span className="category-label">{item.category}</span><p>{item.content}</p></div><div className="proposal-actions"><button onClick={() => edit({ kind: 'proposal', id: item.id }, item)}><Pencil size={15}/> Review & save</button><button onClick={() => void reject(item)} aria-label="Reject suggestion"><X size={16}/></button></div></div>)}</div></section>}
    <div className="memory-section-head saved-head"><div><p className="eyebrow">SAVED KNOWLEDGE</p><h2>My memories <span>{items.length}</span></h2></div><div className="setting-actions"><button className="secondary-button" onClick={() => void downloadMemories()}>Export memory</button><button className="memory-add" onClick={() => edit({ kind: 'new' })}><Plus size={17}/> Add memory</button></div></div>
    <div className="memory-controls"><label className="memory-search"><Search size={17}/><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Search your memories" aria-label="Search memories" /></label><select value={category} onChange={event => setCategory(event.target.value)} aria-label="Filter memory category"><option value="">All categories</option>{categories.map(value => <option key={value} value={value}>{value[0].toUpperCase() + value.slice(1)}</option>)}</select></div>
    {items.length === 0 ? <div className="memory-empty"><div><BookOpen size={25}/></div><h3>{query || category ? 'No matching memories' : 'A little space for what matters'}</h3><p>{query || category ? 'Try another search or category.' : 'Save a preference, project, or goal to help Cado understand you across chats.'}</p>{!query && !category && <button onClick={() => edit({ kind: 'new' })}>Add your first memory <ArrowRight size={16}/></button>}</div> : <div className="memory-list">{items.map(item => <article className="memory-item" key={item.id}><div className="memory-item-main"><span className="category-label">{item.category}</span><p>{item.content}</p>{item.tags.length > 0 && <div className="tag-list">{item.tags.map(tag => <span key={tag}>#{tag}</span>)}</div>}<small>Saved {date(item.created_at)} · Updated {date(item.updated_at ?? item.created_at)} · {item.source.replaceAll('_', ' ')} · importance {item.importance}/5</small></div><div className="memory-item-actions"><button onClick={() => edit({ kind: 'memory', id: item.id }, item)} aria-label={`Edit ${item.content}`}><Pencil size={16}/></button><button onClick={() => void remove(item)} aria-label={`Delete ${item.content}`}><Trash2 size={16}/></button></div></article>)}</div>}
    {items.length > 0 && <button className="clear-memories" onClick={() => void clearAll()}><Trash2 size={15}/> Clear all saved memories</button>}
    {editor && <div className="memory-modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) setEditor(null) }}><div className="memory-modal" role="dialog" aria-modal="true" aria-labelledby="memory-dialog-title"><div className="modal-head"><div><p className="eyebrow">MAKE IT MEANINGFUL</p><h2 id="memory-dialog-title">{editor.kind === 'new' ? 'Add a memory' : editor.kind === 'proposal' ? 'Review suggestion' : 'Edit memory'}</h2></div><button onClick={() => setEditor(null)} aria-label="Close"><X size={19}/></button></div>{error && <div className="error-banner" role="alert"><span>{error}</span></div>}<label>What should Cado remember?<textarea value={form.content} maxLength={1000} rows={4} onChange={event => setForm({ ...form, content: event.target.value })} autoFocus /></label><div className="modal-grid"><label>Category<select value={form.category} onChange={event => setForm({ ...form, category: event.target.value as MemoryCategory })}>{categories.map(value => <option value={value} key={value}>{value[0].toUpperCase() + value.slice(1)}</option>)}</select></label><label>Importance<select value={form.importance} onChange={event => setForm({ ...form, importance: Number(event.target.value) })}>{[1, 2, 3, 4, 5].map(value => <option value={value} key={value}>{value} / 5</option>)}</select></label></div><label>Tags <span>(comma separated, optional)</span><input value={tagsText} onChange={event => setTagsText(event.target.value)} placeholder="python, cado" /></label><p className="modal-note">Saved memories may be sent to the AI engine when relevant to a future chat.</p><div className="modal-actions"><button onClick={() => setEditor(null)}>Cancel</button><button onClick={() => void save()} disabled={!form.content.trim() || busy}><Check size={17}/>{busy ? 'Saving…' : editor.kind === 'proposal' ? 'Approve & save' : 'Save memory'}</button></div></div></div>}
  </div>
}
