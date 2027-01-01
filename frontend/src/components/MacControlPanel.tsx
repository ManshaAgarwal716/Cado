import { useEffect, useRef, useState } from 'react'
import { createTask, getMacStatus, runMacCommand, type AgentTask, type MacStatus } from '../lib/api'
import { isNative, nativeAction } from '../lib/native'
import type { MacApp, MacIntent } from '../lib/macGoals'

export default function MacControlPanel({ intent, onClose, onQueued }: { intent: MacIntent; onClose: () => void; onQueued: (task:AgentTask) => void }) {
  const [status, setStatus] = useState<MacStatus | null>(null)
  const [app, setApp] = useState<MacApp | ''>(intent.app ?? '')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const requestId = useRef(crypto.randomUUID())
  useEffect(() => {
    const refresh = () => void getMacStatus().then(setStatus).catch(() => setError('Could not connect to the native Mac bridge.'))
    refresh(); const timer = window.setInterval(refresh, 1500)
    return () => window.clearInterval(timer)
  }, [])
  useEffect(() => { if (!app && !intent.app) setApp(status?.frontmost ?? status?.last_app ?? '') }, [status])
  const requiresAccessibility = !intent.action || !['open','focus'].includes(intent.action)
  const eventPermissionMissing = intent.action === 'shortcut' && status?.event_posting === false
  async function submit() {
    if (!app || busy) return
    setBusy(true); setError('')
    try {
      const task = intent.action ? await runMacCommand(app, intent.action, intent.arguments ?? {}, requestId.current)
        : await createTask(intent.goal, 'general', undefined, 2, requestId.current, 'review', [], 'changes', 'standard', '', undefined, 'changes', app)
      onQueued(task)
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Could not start Mac work.') }
    finally { setBusy(false) }
  }
  const label = intent.action === 'shortcut' ? intent.arguments?.shortcut?.replaceAll('_',' ') : intent.action
  return <section className="screenshot-organizer mac-control-panel" aria-label="Authorize Mac control">
    <strong>Control your Mac</strong>
    <p>{intent.action ? `Run ${label} in the selected application.` : 'Allow Cado to work inside one selected Mac application for this goal.'}</p>
    {!intent.action && <p><strong>Goal</strong> · {intent.goal.slice(0, 300)}</p>}
    {intent.action === 'type_text' && <p><strong>Text to enter</strong> · {intent.arguments?.text}</p>}
    {intent.action === 'click_button' && <p><strong>Control</strong> · {intent.arguments?.label}</p>}
    <label>Application<select aria-label="Mac application" value={app} onChange={event => {setApp(event.target.value as MacApp | ''); requestId.current = crypto.randomUUID()}}><option value="">Choose an application</option>{status?.apps.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
    {intent.action === 'shortcut' && ['paste','cut','save','quit','close_window','backspace','enter','undo','redo'].includes(intent.arguments?.shortcut ?? '') && <p>Review the target before continuing. This shortcut may change content, close a window, or paste from your clipboard. Cado does not read clipboard contents.</p>}
    {!intent.action && <p>Window metadata may be used by the AI engine. Keyboard actions and text entry require exact approval.</p>}
    {!status?.available ? <p role="status">{status ? 'Open the native Cado app to enable Mac control.' : 'Checking native Mac connection…'}</p> : (requiresAccessibility && !status.accessibility) || eventPermissionMissing ? <><p>{!status.accessibility ? 'macOS Accessibility permission is required for this action.' : 'macOS keyboard event permission is required for this action.'}</p>{isNative() && <button onClick={() => nativeAction('mac_permission')}>Grant Accessibility permission</button>}</> : <p role="status">Mac connection ready.</p>}
    {error && <p role="alert">{error}</p>}
    <button className="primary-button" disabled={busy || !app || !status?.available || (requiresAccessibility && !status.accessibility) || eventPermissionMissing} onClick={() => void submit()}>{busy ? 'Starting…' : 'Allow and run'}</button>
    <button disabled={busy} onClick={onClose}>Cancel</button>
  </section>
}
