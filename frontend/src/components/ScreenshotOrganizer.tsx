import { useState } from 'react'
import { previewScreenshots, queueScreenshots, type ScreenshotPreview, type AgentTask } from '../lib/api'

// Recognize the explicit Desktop screenshot organization workflow, including "ss".
export function screenshotDestination(goal: string): string | null {
  if (!/\bdesktop\b/i.test(goal) || !/\b(screenshots?|screen shots?|ss)\b/i.test(goal)
    || !/\b(move|organize|organise|arrange|put|collect|group|sort|gather)\b/i.test(goal)
    || !/\bfolder\b/i.test(goal)) return null
  // Other explicit or ambiguous folder names can be edited before inspection.
  const named = goal.match(/\bfolder\s+(?:named|called)\s+["']?([\w -]{1,50}?)["']?(?=\s+(?:and|on|in|then)\b|[.!?,]|$)/i)
  const short = goal.match(/\b(?:a|an|the)\s+([\w-]+)\s+folder\b/i)
  return named?.[1].trim() || short?.[1] || (/\bss\b/i.test(goal) ? 'ss' : 'Screenshots')
}

export default function ScreenshotOrganizer({ destination, onClose, onQueued }: {
  destination: string; onClose: () => void; onQueued: (task: AgentTask) => void
}) {
  const [folder, setFolder] = useState(destination)
  const [preview, setPreview] = useState<ScreenshotPreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function inspect() {
    setBusy(true); setError('')
    try { setPreview(await previewScreenshots(folder)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not inspect Desktop.') }
    finally { setBusy(false) }
  }
  async function confirm() {
    if (!preview) return
    setBusy(true); setError('')
    try { onQueued(await queueScreenshots(preview.preview_id)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not queue the move.') }
    finally { setBusy(false) }
  }
  return <section className="screenshot-organizer" aria-label="Organize Desktop screenshots">
    <strong>Organize Desktop screenshots</strong>
    {!preview ? <>
      <p>Inspect standard screenshot filenames on your Desktop. File contents stay on your Mac.</p>
      <label>Folder name<input value={folder} onChange={event => setFolder(event.target.value)} maxLength={80}/></label>
      <button className="primary-button" disabled={busy || !folder.trim()} onClick={() => void inspect()}>{busy ? 'Inspecting…' : 'Inspect Desktop screenshots'}</button>
    </> : <>
      <p>Move {preview.files.length} screenshot{preview.files.length !== 1 ? 's' : ''} to <strong>{preview.destination}</strong>. Existing files will be preserved.</p>
      <details><summary>Review {preview.files.length} filename{preview.files.length !== 1 ? 's' : ''}</summary><ul>{preview.files.map(file => <li key={file.name}>{file.name}{file.target !== file.name ? ' → ' + file.target : ''}</li>)}</ul></details>
      <button className="primary-button" disabled={busy} onClick={() => void confirm()}>{busy ? 'Queuing…' : 'Move ' + preview.files.length + ' screenshot' + (preview.files.length === 1 ? '' : 's')}</button>
      <button disabled={busy} onClick={() => setPreview(null)}>Change folder</button>
    </>}
    {error && <p role="alert">{error}</p>}
    <button disabled={busy} onClick={onClose}>Cancel</button>
  </section>
}
