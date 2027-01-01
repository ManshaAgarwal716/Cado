import { useEffect, useState } from 'react'
import { checkLocalSearchHealth, clearLocalSearchCache, getLocalSearchSettings, getLocalSearchStartup, saveLocalSearchSettings, startLocalSearch, testLocalSearch, type LocalSearchState, type ProviderResult, type SearchResult } from '../lib/api'

export default function LocalSearchCard({status}: {status?: ProviderResult}) {
  const [data, setData] = useState<LocalSearchState>()
  const [result, setResult] = useState<ProviderResult & {results?: SearchResult[]}>()
  const [query, setQuery] = useState('Python asyncio Task official documentation')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [instructions, setInstructions] = useState(false)
  useEffect(() => { void getLocalSearchSettings().then(setData).catch(() => setError('Could not load local search settings.')) }, [])
  const startup = data?.startup
  useEffect(() => {
    if (!startup?.starting) return
    const timer = window.setInterval(() => {
      void getLocalSearchStartup().then(value => setData(prev => prev && ({...prev, startup:value}))).catch(() => {})
    }, 1500)
    return () => window.clearInterval(timer)
  }, [startup?.starting])
  const settings = data?.settings
  const displayed = result ?? status?.last_check ?? status
  function update<K extends keyof LocalSearchState['settings']>(key: K, value: LocalSearchState['settings'][K]) {
    setData(prev => prev && ({...prev, settings: {...prev.settings, [key]: value}}))
  }
  async function perform(action: 'save' | 'health' | 'test' | 'clear' | 'start') {
    if (action === 'clear' && !window.confirm('Clear reusable web search and public page cache? Existing reports and task evidence remain saved.')) return
    setBusy(true); setError('')
    try {
      if (action === 'save' && settings) { setData(await saveLocalSearchSettings(settings)); setResult(undefined) }
      if (action === 'start') { const state = await startLocalSearch(); setData(prev => prev && ({...prev, startup:state})); setResult(undefined) }
      if (action === 'health') setResult(await checkLocalSearchHealth())
      if (action === 'test') { setResult(await testLocalSearch(query.trim())); setData(await getLocalSearchSettings()) }
      if (action === 'clear') { const cache = await clearLocalSearchCache(); setData(prev => prev && ({...prev, cache})) }
    } catch (err) { setError(err instanceof Error ? err.message : 'Search action failed.') }
    finally { setBusy(false) }
  }
  return <section className="setting-card provider-card">
    <div className="setting-card-title"><div><h2>Free local search</h2><p>SearXNG · Private localhost service</p></div><span className={`connection-tag ${displayed?.state === 'healthy' ? 'good' : ''}`}>{displayed?.state?.replaceAll('_',' ') ?? 'Ready to test'}</span></div>
    <p>Search needs no API key. Local results and public pages can be reused within your freshness window. Upstream search engines may throttle or refuse requests.</p>
    {startup?.managed && <div className="setting-actions"><button className="secondary-button" disabled={busy || startup.starting || startup.state === 'external'} onClick={() => void perform('start')}>{startup.starting ? 'Starting local search…' : 'Start local search'}</button></div>}
    {startup?.managed && <p role="status" className="provider-message">{startup.message}</p>}
    <button className="text-button" onClick={() => setInstructions(!instructions)}>Search setup instructions</button>
    {instructions && <div className="permission-explainer"><p>Cado starts the local service automatically when launched, if Docker Desktop is installed. To troubleshoot manually, open Docker Desktop and run this from the Cado project folder:</p><pre><code>./search/start.sh</code></pre><p>Then use Check service and Test live query below. <a href="https://docs.searxng.org/admin/installation-docker.html" target="_blank" rel="noreferrer">Official installation guide ↗</a></p></div>}
    {settings && <><label>Search provider<select value={settings.provider} onChange={event => update('provider',event.target.value as typeof settings.provider)}><option value="searxng">Local SearXNG (free)</option><option value="tavily">Tavily keyless (optional)</option></select></label>
    <label>Local endpoint<input value={settings.endpoint} onChange={event => update('endpoint',event.target.value)} placeholder="http://127.0.0.1:8888"/></label>
    <label><input type="checkbox" checked={settings.auto_start ?? true} onChange={event => update('auto_start',event.target.checked)}/> Start local search when Cado opens</label>
    <label><input type="checkbox" checked={settings.direct_free_fallback} onChange={event => update('direct_free_fallback',event.target.checked)}/> Use anonymous public API if local service cannot connect</label>
    <label><input type="checkbox" checked={settings.tavily_fallback} onChange={event => update('tavily_fallback',event.target.checked)}/> Allow optional Tavily fallback</label>
    <label>Cache freshness (hours)<input type="number" min={1} max={168} value={settings.cache_hours} onChange={event => update('cache_hours',Number(event.target.value))}/></label>
    <label>Daily upstream request limit<input type="number" min={1} max={500} value={settings.daily_requests} onChange={event => update('daily_requests',Number(event.target.value))}/></label>
    <label>Searches per task<input type="number" min={1} max={12} value={settings.task_searches} onChange={event => update('task_searches',Number(event.target.value))}/></label>
    <button className="secondary-button" disabled={busy} onClick={() => void perform('save')}>Save search settings</button>
    <p>{data.cache.searches} cached searches · {data.cache.pages} public pages · {(data.cache.bytes / 1024).toFixed(1)} KB · {data.cache.requests_today} upstream requests today · {data.cache.requests_this_month ?? 0}/{data.cache.monthly_limit ?? 900} this month</p>
    <button className="text-button" disabled={busy} onClick={() => void perform('clear')}>Clear research cache</button></>}
    <label>Test query<input value={query} onChange={event => setQuery(event.target.value)}/></label>
    <div className="setting-actions"><button className="secondary-button" disabled={busy} onClick={() => void perform('health')}>Check service</button><button className="primary-button" disabled={busy || query.trim().length < 2} onClick={() => void perform('test')}>{busy ? 'Working…' : 'Test live query'}</button></div>
    {displayed?.message && <p className="provider-message" role="status">{displayed.message}</p>}
    {result?.results?.map(item => <p key={item.url}><a href={item.url} target="_blank" rel="noreferrer">{item.title || item.url} ↗</a> {item.engines?.join(', ')}</p>)}
    {error && <p className="error-banner" role="alert">{error}</p>}
  </section>
}
