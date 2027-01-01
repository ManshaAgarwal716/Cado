import { useEffect, useState } from 'react'
import { downloadText } from '../lib/native'
import { FileText } from 'lucide-react'
import { getDocument, listDocuments, type DocumentDetail, type DocumentSummary } from '../lib/api'
export default function DocumentsPage() {
  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  const [selected, setSelected] = useState<DocumentDetail | null>(null)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const matches = documents.filter(doc => doc.name.toLowerCase().includes(query.toLowerCase()))
  useEffect(() => { void listDocuments().then(setDocuments).catch(() => setError('Could not load documents.')).finally(() => setLoading(false)) }, [])
  return <div className="settings-page"><p className="eyebrow">YOUR WORKSPACE</p><h1>Documents</h1><p>Reports Cado saved locally from real agent tasks.</p>{error && <p role="alert">{error}</p>}<label className="document-search">Search reports<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Find a report by title"/></label><div className="planner-card document-library">{loading ? <p>Loading reports…</p> : matches.length === 0 ? <p>{query ? 'No matching reports.' : 'No saved documents yet. Start a research task to create one.'}</p> : matches.map(doc => <button key={doc.id} onClick={() => void getDocument(doc.id).then(setSelected).catch(() => setError('Could not open document.'))}><FileText size={19}/><span>{doc.name}</span><small>{new Date(doc.created_at).toLocaleString()}</small></button>)}</div>{selected && <div className="document-modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) setSelected(null) }}><div className="document-modal" role="dialog" aria-modal="true" aria-label={selected.name}><div><h2>{selected.name}</h2><button onClick={() => setSelected(null)} aria-label="Close">×</button></div><small>{selected.path}</small><button className="secondary-button" onClick={() => downloadText(`${selected.name}.${selected.kind === 'markdown' ? 'md' : 'txt'}`, selected.content)}>Export report</button><pre>{selected.content}</pre></div></div>}</div>
}
