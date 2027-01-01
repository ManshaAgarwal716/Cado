import { neutralAIText } from '../lib/api'
import { downloadText } from '../lib/native'
import { useState } from 'react'
import { getTaskEvidence, type TaskEvidence as Evidence } from '../lib/api'

export default function TaskEvidence({ taskId }: { taskId: string }) {
  const [report, setReport] = useState<Evidence | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function load() {
    setLoading(true)
    setError('')
    try { setReport(await getTaskEvidence(taskId)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not load task evidence.') }
    finally { setLoading(false) }
  }

  return <div className="detail-section">
    <h3>Evidence</h3>
    <button onClick={() => void load()} disabled={loading}>{loading ? 'Loading…' : report ? 'Refresh evidence' : 'View evidence'}</button>
    {error && <p role="alert">{error}</p>}
    {report && <>
      <button className="secondary-button" onClick={() => downloadText(`cado-evidence-${taskId}.json`, JSON.stringify(report, null, 2), 'application/json')}>Export evidence</button><p><strong>{report.verification.passed ? 'Verified' : report.outcome}</strong> · {report.actions.length} recorded tool results</p>
      {report.actions.some(action => action.provider || action.retrieval_method) && <details><summary>Research retrieval methods</summary>{report.actions.filter(action => action.provider || action.retrieval_method).map(action => <p key={action.event_id}>{action.tool} · {(action.retrieval_method || action.provider)?.replaceAll('_', ' ')}</p>)}</details>}{report.limitations.map(limit => <p key={limit}>{limit}</p>)}
      {report.checks.map(check => <p key={check.event_id}>{check.command} · {check.passed ? 'Passed' : 'Failed'} · exit {check.exit_code ?? 'unavailable'}</p>)}
      {report.documents.map(doc => <p key={doc.id}>{doc.name} · <code>{doc.path}</code></p>)}
      {report.claims.map((claim, index) => <details key={index}>
        <summary>{claim.status.replaceAll('_', ' ')} · {claim.claim}</summary>
        {claim.citations.map((citation, i) => <blockquote key={i}>{citation.quote}<br /><a href={citation.url} target="_blank" rel="noreferrer">Source page</a></blockquote>)}
      </details>)}
      {report.clarifications?.map(item => <p key={item.event_id}>{item.question ? `Question: ${item.question} (recommended: ${item.recommended})` : `Your answer: ${item.answer}`}</p>)}
      {!!report.file_copies?.length && <details><summary>{report.file_copies.length} verified copies</summary>{report.file_copies.map((copy,i) => <p key={i}>{copy.source} → {copy.destination}</p>)}</details>}
      {!!report.file_moves?.length && <details><summary>{report.file_moves.length} verified file moves</summary>{report.file_moves.map((move, i) => <p key={i}>{move.source} → {move.destination}</p>)}</details>}
      {!!report.mac_actions?.length && <details open><summary>Native Mac actions</summary>{report.mac_actions.map((action, i) => <p key={i}><strong>{action.verified ? 'Verified' : action.dispatched ? 'Dispatched · outcome unverified' : 'Observed'}</strong> · {action.message}</p>)}</details>}
      {report.errors.map(item => <p key={item.event_id}>{neutralAIText(item.message)}</p>)}
      {report.model_usage.length > 0 && <p>{report.model_usage.reduce((total, call) => total + call.total_tokens, 0).toLocaleString()} tokens
        {report.model_usage.some(call => call.usage_reported === false) ? ' (includes reserved estimates)' : ''}
        {report.model_usage.every(call => call.estimated_cost_usd != null)
          ? ` · list-price estimate $${report.model_usage.reduce((cost, call) => cost + Number(call.estimated_cost_usd), 0).toFixed(4)}` : ''}</p>}
    </>}
  </div>
}
