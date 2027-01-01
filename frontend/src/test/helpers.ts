import { vi } from 'vitest'

export const json = (value: unknown, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => value }) as Response
export const emptyOverview = { personal_tasks: [], reminders: [], active_agent_tasks: [], pending_approvals: 0, recent_documents: [], projects: [], notifications: [] }
export const settings = { notifications_enabled: true, quiet_mode: false, voice_auto_speak: false, voice_rate: 1, voice_name: '', companion_visible: true, task_concurrency: 2, agent_queue_enabled: true, model: 'test-model', groq_configured: false, tavily_status: { state: 'keyless' }, workspace: '/tmp/cado', projects_root: '/tmp' }
export function appFetch(overrides: (path: string, options?: RequestInit) => Response | Promise<Response> | undefined = () => undefined) {
  const mock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = String(input)
    const custom = overrides(path, options)
    if (custom) return custom
    if (path.includes('/api/health')) return json({ status: 'ok' })
    if (path.includes('/api/conversations')) return json([])
    if (path.includes('/api/memories/proposals')) return json([])
    if (path.includes('/api/overview')) return json(emptyOverview)
    if (path === '/api/providers/search/settings') return json({settings:{provider:'searxng',endpoint:'http://127.0.0.1:8888',tavily_fallback:false,direct_free_fallback:true,auto_start:true,cache_hours:6,daily_requests:30,task_searches:5,language:'en'},cache:{searches:2,pages:3,bytes:1024,requests_today:3,requests_this_month:3,monthly_limit:900}})
    if (path === '/api/providers/status') return json({ groq: { state: 'missing_key' }, tavily: { state: 'keyless' } })
    if (path.includes('/api/settings')) return json(settings)
    if (path.includes('/api/notifications')) return json([])
    if (path.includes('/api/personal-tasks')) return json([])
    if (path.includes('/api/reminders')) return json([])
    if (path.includes('/api/scheduled-tasks')) return json([])
    if (path.includes('/api/tasks')) return json([])
    if (path.includes('/api/projects')) return json([])
    if (path.includes('/api/documents')) return json([])
    return json({ detail: `Unhandled ${path}` }, 404)
  })
  vi.stubGlobal('fetch', mock)
  return mock
}
export function sse(events: Array<[string, unknown]>): Response {
  const encoded = new TextEncoder().encode(events.map(([type,data]) => `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`).join(''))
  return { ok: true, status: 200, body: new ReadableStream({ start(controller) { controller.enqueue(encoded); controller.close() } }) } as Response
}
