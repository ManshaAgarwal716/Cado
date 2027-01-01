import { useEffect, useState } from 'react'
import { getMacStatus, type MacStatus } from '../lib/api'
import { isNative, nativeAction } from '../lib/native'

export default function MacControlSettings() {
  const [status, setStatus] = useState<MacStatus | null>(null)
  useEffect(() => {
    const refresh = () => void getMacStatus().then(setStatus).catch(() => {})
    refresh(); const timer = window.setInterval(refresh, 2000); return () => window.clearInterval(timer)
  }, [])
  return <section className="setting-card"><h2>Mac control</h2>
    <p>Native connection: {status?.available ? 'Connected' : 'Unavailable'}</p>
    <p>Accessibility permission: {status?.accessibility ? 'Granted' : 'Required for keyboard control'}</p>
    {status?.event_posting != null && <p>Keyboard event permission: {status.event_posting ? 'Granted' : 'Required'}</p>}
    {isNative() && (!status?.accessibility || status.event_posting === false) && <button className="secondary-button" onClick={() => nativeAction('mac_permission')}>Grant Accessibility permission</button>}
    {isNative() && <button className="secondary-button" onClick={() => nativeAction('mac_settings')}>Open macOS Accessibility settings</button>}
    {status?.identity && <details><summary>Native permission diagnostics</summary>
      <p>Authorization is checked by the actual Cado process running the Mac tools.</p>
      <dl>
        <dt>Process ID</dt><dd>{status.identity.pid ?? 'Unknown'}</dd>
        <dt>Bundle ID</dt><dd>{status.identity.bundle_id ?? 'Unknown'}</dd>
        <dt>Application to authorize</dt><dd style={{overflowWrap:'anywhere'}}>{status.identity.bundle_path ?? 'Unknown'}</dd>
        <dt>Signing identity</dt><dd>{status.identity.signer ?? status.identity.signature ?? 'Unknown'}</dd>
        <dt>Designated requirement</dt><dd style={{overflowWrap:'anywhere'}}>{status.identity.designated_requirement ?? 'Unknown'}</dd>
        <dt>Code hash</dt><dd style={{overflowWrap:'anywhere'}}>{status.identity.code_hash ?? 'Unknown'}</dd>
      </dl>
      {status.identity.signature === 'ad_hoc' && <p>Ad-hoc signing changes identity when native code is rebuilt. Set up Cado's persistent local signing certificate to prevent repeated permission resets.</p>}
      {!status.accessibility && <p>If the listed application is enabled in macOS but this check is denied, the previous authorization may refer to an older signing identity. Reauthorize the listed application once after stable signing.</p>}
    </details>}
    <p>Give a goal or say a keyboard shortcut in Cado. Choose the application for the task. Cado can open and focus apps, inspect window metadata, and send supported shortcuts. It requests review before sensitive agent-selected actions.</p>
    <small>Clipboard contents and secure fields are excluded from model access. Browser and Terminal actions are limited to safe shortcuts.</small>
  </section>
}
