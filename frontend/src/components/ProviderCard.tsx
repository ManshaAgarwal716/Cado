import { useEffect, useState } from 'react'
import { checkProvider, neutralAIText, disconnectProvider, useEnvironmentProvider, type ProviderResult } from '../lib/api'
import { isNative, nativeAction } from '../lib/native'

export default function ProviderCard({ provider, status, onChanged }: { provider: 'groq' | 'tavily'; status?: ProviderResult; onChanged: () => void }) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<ProviderResult | null>(null)
  const [instructions, setInstructions] = useState(false)
  const label = provider === 'groq' ? 'AI Engine' : 'Tavily'
  const displayed = ['rate_limited','configuration','budget'].includes(status?.state ?? '') || (status?.state === 'missing_key' && result?.state === 'healthy') ? status : result ?? status?.last_check ?? status
  const configured = status?.credential_configured ?? (status?.state !== 'missing_key' && !!status)
  useEffect(() => {
    function handle(event: Event) { const detail = (event as CustomEvent<ProviderResult & {provider: string}>).detail; if (detail.provider === provider) { setResult(detail); onChanged() } }
    window.addEventListener('cado-credential-result', handle)
    return () => window.removeEventListener('cado-credential-result', handle)
  }, [provider, onChanged])
  async function run(action: 'check' | 'disconnect') {
    if (action === 'disconnect' && !window.confirm(`Disconnect ${label} for this Cado installation?`)) return
    setBusy(true); setResult(null)
    try { setResult(await (action === 'check' ? checkProvider(provider) : disconnectProvider('groq'))); onChanged() }
    catch (error) { setResult({ state: 'error', message: error instanceof Error ? error.message : 'Provider action failed.' }) }
    finally { setBusy(false) }
  }
  function configure() { if (isNative()) nativeAction(`credential:${provider}`); else setInstructions(value => !value) }
  async function useEnvironment() {
    if (!window.confirm(`Use the backend environment for ${label}? This removes the private key override for this provider.`)) return
    setBusy(true)
    try { setResult(await useEnvironmentProvider('groq')); onChanged() }
    catch { setResult({ state: 'error', message: 'Could not restore environment configuration.' }) }
    finally { setBusy(false) }
  }
  if (provider === 'tavily') return <section className="setting-card provider-card">
    <div className="setting-card-title"><div><h2>Tavily</h2><p>Optional free keyless web search and page extraction</p></div><span className={`connection-tag ${displayed?.state === 'healthy' ? 'good' : ''}`}>{displayed?.state?.replaceAll('_', ' ') ?? 'Keyless'}</span></div>
    <p>Search and Extract work without an account, API key, or payment details. Free access is rate-limited. <a href="https://docs.tavily.com/documentation/keyless" target="_blank" rel="noreferrer">Keyless documentation ↗</a></p>
    <div className="setting-actions"><button className="primary-button" disabled={busy} onClick={() => void run('check')}>{busy ? 'Checking…' : 'Check Tavily'}</button></div>
    {displayed?.message && <p role="status" className="provider-message">{displayed.message}</p>}
    {displayed?.checked_at && <small>Last checked {new Date(displayed.checked_at).toLocaleString()}</small>}
    {status?.retry_at && <small>Retry after {new Date(status.retry_at * 1000).toLocaleString()}.</small>}<small>The check uses a small real search and extraction.</small>
    {status?.search_fallback && <details><summary>Optional search fallback: {status.search_fallback.state.replaceAll('_',' ')}</summary><p>Tavily is optional; local SearXNG is the default. If you already have a valid Brave Search key and want to use its plan, set <code>CADO_SEARCH_FALLBACK=brave</code> and <code>BRAVE_SEARCH_API_KEY</code> in the private backend environment file, then restart Cado. It is disabled by default; no paid provider is required.</p></details>}
  </section>
  return <section className="setting-card provider-card"><div className="setting-card-title"><div><h2>{label}</h2><p>Model reasoning, chat and agent decisions</p></div><span className={`connection-tag ${displayed?.state === 'healthy' ? 'good' : ''}`}>{displayed?.state === 'healthy' ? 'Connected' : displayed?.state === 'missing_key' ? 'Key required' : displayed?.state === 'configured' ? 'Ready to test' : displayed?.state?.replaceAll('_', ' ') ?? 'Checking'}</span></div><p>{configured ? 'A key is configured. Test the connection to verify access.' : 'A key is needed to activate this integration.'} <a href="https://console.groq.com/keys" target="_blank" rel="noreferrer">Get an API key ↗</a></p>{instructions && <div className="permission-explainer"><p>Enter or replace the key in the native Cado app using its secure macOS prompt. For browser development, set the AI credential using the supported variable in the ignored backend environment file, restart the backend, and refresh configuration.</p><button className="secondary-button" onClick={() => { setResult(null); onChanged() }}>Refresh configuration</button><button className="secondary-button" disabled={busy} onClick={() => void useEnvironment()}>Use backend environment</button></div>}<div className="setting-actions"><button className="secondary-button" disabled={busy} onClick={configure}>{isNative() ? configured ? 'Replace key' : 'Add API key' : 'Key setup instructions'}</button><button className="primary-button" disabled={busy} onClick={() => void run('check')}>{busy ? 'Working…' : `Check ${label}`}</button>{configured && <button className="text-button danger-text" disabled={busy} onClick={() => void run('disconnect')}>Disconnect</button>}</div>{displayed?.message && <p role="status" className="provider-message">{neutralAIText(displayed.message)}{displayed.provider_code && ` (${displayed.provider_code})`}</p>}{displayed?.checked_at && <small>Last checked {new Date(displayed.checked_at).toLocaleString()}</small>}{displayed?.retry_at && <small>Retry after {new Date(displayed.retry_at * 1000).toLocaleString()}.</small>}{displayed?.fallback_used && <small>The configured backup model was used for this check.</small>}<small>Native setup uses a secure macOS input. Stored keys are never returned to this interface.</small></section>
}
