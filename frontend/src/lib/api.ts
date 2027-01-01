import { isNative, nativeAction } from './native'
// Legacy persisted system messages are displayed in neutral product language.
export const neutralAIText = (value: string) => value.replace(/GROQ_API_KEY/g, 'AI credential').replace(/\bGroq(?:Cloud)?\b/gi, 'AI engine')
export type ChatMessage = { role: 'user' | 'assistant'; content: string }
export type ConversationSummary = { id: string; title: string; created_at: string; updated_at: string }
export type ChatUsage = { fallback_used?: boolean; total_tokens: number; usage_reported: boolean; estimated_cost_usd?: string | null; model?: string }
export type Conversation = ConversationSummary & { usage?: ChatUsage | null; messages: (ChatMessage & { created_at: string })[] }

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try { response = await fetch(`/api${path}`, options) }
  catch { throw new Error('Can’t reach Cado’s backend. Make sure the Python server is running.') }
  if (response.status === 204) return undefined as T
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = typeof data === 'object' && data !== null && 'detail' in data ? data.detail : null
    throw new Error(typeof detail === 'string' ? neutralAIText(detail) : 'Something went wrong. Please try again.')
  }
  return data as T
}

const json = (value: object): RequestInit => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) })

export const listConversations = (query = '') => api<ConversationSummary[]>(`/conversations?q=${encodeURIComponent(query)}`)
export const getConversation = (id: string) => api<Conversation>(`/conversations/${encodeURIComponent(id)}`)
export const postMessage = (message: string, id?: string) => api<Conversation>(id ? `/conversations/${encodeURIComponent(id)}/messages` : '/conversations/messages', { method: 'POST', ...json({ message }) })
export async function streamMessage(message: string, id: string | undefined, onDelta: (text: string) => void, signal: AbortSignal): Promise<Conversation> {
  const path = id ? `/conversations/${encodeURIComponent(id)}/messages/stream` : '/conversations/messages/stream'
  const response = await fetch(`/api${path}`, { method: 'POST', ...json({ message }), signal })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw new Error(typeof data?.detail === 'string' ? neutralAIText(data.detail) : `Chat request failed (${response.status}).`)
  }
  if (!response.body) return postMessage(message, id)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let saved: Conversation | null = null
  while (true) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done })
    let end: number
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, end)
      buffer = buffer.slice(end + 2)
      const event = block.split('\n').find(line => line.startsWith('event: '))?.slice(7)
      const dataLine = block.split('\n').find(line => line.startsWith('data: '))?.slice(6)
      if (!event || !dataLine) continue
      const data: unknown = JSON.parse(dataLine)
      if (event === 'delta' && typeof data === 'object' && data !== null && 'text' in data && typeof data.text === 'string') onDelta(data.text)
      if (event === 'error') {
        const detail = typeof data === 'object' && data !== null && 'detail' in data ? neutralAIText(String(data.detail)) : 'Chat stream failed.'
        const retryAt = typeof data === 'object' && data !== null && 'retry_at' in data && typeof data.retry_at === 'number' ? data.retry_at : null
        throw new Error(detail + (retryAt ? ` Try again after ${new Date(retryAt * 1000).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'})}. Your draft is preserved.` : ''))
      }
      if (event === 'done' && typeof data === 'object' && data !== null && 'conversation' in data) saved = { ...(data.conversation as Conversation), usage: 'usage' in data ? data.usage as ChatUsage | null : null }
    }
    if (done) break
  }
  if (!saved) throw new Error('Chat ended before a response was saved.')
  return saved
}
export const renameConversation = (id: string, title: string) => api<Conversation>(`/conversations/${encodeURIComponent(id)}`, { method: 'PATCH', ...json({ title }) })
export const deleteConversation = (id: string) => api<void>(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const getHealth = () => api<{ status: string }>('/health')

export type MemoryCategory = 'preference' | 'personal' | 'project' | 'goal' | 'workflow' | 'fact' | 'summary'
export type MemoryInput = { content: string; category: MemoryCategory; importance: number; tags: string[] }
export type Memory = MemoryInput & { id: string; source: string; created_at: string; updated_at: string }
export type MemoryProposal = MemoryInput & { id: string; source: string; created_at: string }

export const listMemories = (query = '', category = '') => api<Memory[]>(`/memories?q=${encodeURIComponent(query)}${category ? `&category=${encodeURIComponent(category)}` : ''}`)
export const exportMemories = () => api<Memory[]>('/memories/export')
export const createMemory = (data: MemoryInput) => api<Memory>('/memories', { method: 'POST', ...json(data) })
export const updateMemory = (id: string, data: MemoryInput) => api<Memory>(`/memories/${encodeURIComponent(id)}`, { method: 'PUT', ...json(data) })
export const deleteMemory = (id: string) => api<void>(`/memories/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const clearMemories = () => api<{ deleted: number }>('/memories/clear', { method: 'POST', ...json({ confirm: 'DELETE ALL MEMORIES' }) })
export const listProposals = () => api<MemoryProposal[]>('/memories/proposals')
export const approveProposal = (id: string, data: MemoryInput) => api<Memory>(`/memories/proposals/${encodeURIComponent(id)}/approve`, { method: 'POST', ...json(data) })
export const rejectProposal = (id: string) => api<void>(`/memories/proposals/${encodeURIComponent(id)}`, { method: 'DELETE' })

export type TaskStatus = 'pending' | 'planning' | 'running' | 'awaiting_approval' | 'awaiting_input' | 'paused' | 'completed' | 'failed' | 'cancelled'
export type AgentTask = {
  id: string; kind: 'general' | 'research' | 'coding' | 'browser'; goal: string; status: TaskStatus;
  plan: string[]; current_step: string; result: string; error: string; tool_calls: number;
  project_id: string | null; priority: number; attempts: number; started_at: string | null; created_at: string; updated_at: string; completed_at: string | null; provider_resume_at?: number | null; scope?: { autonomy?: ProjectAutonomy; project_path?: string; required_checks?: ProjectCheck[]; delivery?: ProjectDelivery; research_depth?: ResearchDepth; research_focus?: string };
}
export type TaskEvent = { id: number; kind: string; summary: string; detail: Record<string, unknown>; created_at: string }
export type Approval = { id: string; task_id: string; tool_name: string; arguments: Record<string, unknown>; status: string }
export type ResearchSource = { title: string; url: string; snippet: string; content: string; retrieved_at: string }
export type DocumentSummary = { id: string; task_id: string | null; name: string; kind: string; created_at: string }
export type DocumentDetail = DocumentSummary & { path: string; content: string }
export type Change = { id: string; task_id: string; project_id: string; diff: string; status: string; created_at: string }
export type TaskFeedback = { id: string; task_id: string; helpful: number; correction: string; created_at: string }
export type TaskDetail = AgentTask & { events: TaskEvent[]; approvals: Approval[]; sources: ResearchSource[]; documents: DocumentSummary[]; changes: Change[]; feedback?: TaskFeedback[] }
export type ProjectAutonomy = 'review' | 'workspace' | 'trusted'
export type ProjectCheck = 'pytest' | 'npm_test' | 'npm_build' | 'npm_lint' | 'npm_smoke'
export type ResearchDepth = 'quick' | 'standard' | 'thorough'
export type ProjectDelivery = 'changes' | 'inspection'
export type LocalLocation = 'desktop' | 'documents' | 'downloads' | 'pictures'
export type TaskEvidence = {
  outcome: string
  verification: { passed: boolean; reason: string }
  actions: { event_id: number; tool: string; provider?: string; retrieval_method?: string }[]
  checks: { event_id: number; command: string; exit_code: number | null; passed: boolean }[]
  documents: { id: string; name: string; path: string }[]
  claims: { claim: string; status: string; citations: { url: string; quote: string }[] }[]
  errors: { event_id: number; message: string }[]
  limitations: string[]
  clarifications?: {event_id: number; kind: string; question?: string; recommended?: string; answer?: string}[]
  mac_actions?: {tool:string; verified:boolean; dispatched:boolean; message:string; observation?:Record<string,unknown>}[];
  file_copies?: { source: string; destination: string }[];
  file_moves?: { source: string; destination: string }[];
  model_usage: { total_tokens: number; estimated_cost_usd?: string | null; usage_reported?: boolean }[]
}
export type Project = { id: string; name: string; path: string; summary: string; created_at: string }
export type ProjectInspection = { name: string; path: string; files: string[]; languages: Record<string, number>; config_and_relevant_files: Record<string, string>; git: { branch: string; status: string } }

export const listTasks = (kind = '') => api<AgentTask[]>(`/tasks${kind ? `?kind=${kind}` : ''}`)
export const getTask = (id: string) => api<TaskDetail>(`/tasks/${encodeURIComponent(id)}`)
export const getTaskEvidence = (id: string) => api<TaskEvidence>(`/tasks/${encodeURIComponent(id)}/evidence`)
function stopVoice() { window.dispatchEvent(new Event('cado-emergency-stop')); if (isNative()) { nativeAction('voice_stop_all'); nativeAction('mac_stop_all') } }
export const emergencyStop = () => { stopVoice(); return api<{ cancelled: string[] }>('/tasks/emergency-stop', { method: 'POST' }) }
export const postTaskFeedback = (id: string, helpful: boolean, correction: string) => api<TaskFeedback>(`/tasks/${encodeURIComponent(id)}/feedback`, { method: 'POST', ...json({ helpful, correction }) })
export const createTask = (goal: string, kind: AgentTask['kind'], projectId?: string, priority = 2, requestId?: string,
  autonomy: ProjectAutonomy = 'review', requiredChecks: ProjectCheck[] = [], delivery: ProjectDelivery = 'changes', researchDepth: ResearchDepth = 'standard', researchFocus = '', localLocation?: LocalLocation, localDelivery: ProjectDelivery = 'changes', macApp?: import('./macGoals').MacApp, localSource?: LocalLocation) =>
  api<AgentTask>('/tasks', { method: 'POST', ...json({ goal, kind, project_id: projectId ?? null,
    priority, client_request_id: requestId ?? null, autonomy, required_checks: requiredChecks, delivery, research_depth: researchDepth, research_focus: researchFocus, ...(localLocation ? { local_location: localLocation, local_delivery: localDelivery } : {}), ...(macApp ? {mac_app: macApp} : {}), ...(localSource ? {local_source:localSource} : {}) }) })
export const taskAction = (id: string, action: 'pause' | 'resume' | 'cancel' | 'retry') => { if (action === 'cancel') stopVoice(); return api<TaskDetail>(`/tasks/${encodeURIComponent(id)}/${action}`, { method: 'POST' }) }
export const answerClarification = (taskId: string, eventId: number, answer: string) => api<TaskDetail>(`/tasks/${encodeURIComponent(taskId)}/clarification`, { method:'POST', ...json({event_id:eventId,answer}) })
export const decideApproval = (id: string, approve: boolean) => api<TaskDetail>(`/approvals/${encodeURIComponent(id)}/decision`, { method: 'POST', ...json({ approve }) })
export type ScheduledTask = { id: string; goal: string; kind: 'general' | 'research' | 'browser'; due_at: string; repeat_rule: 'none' | 'daily' | 'weekly'; status: 'active' | 'paused' | 'finished'; last_task_id: string | null; last_enqueued_at: string | null }
export const getScheduledHistory = (id: string) => api<AgentTask[]>(`/scheduled-tasks/${encodeURIComponent(id)}/history`)
export const listScheduledTasks = () => api<ScheduledTask[]>('/scheduled-tasks')
export const createScheduledTask = (goal: string, kind: ScheduledTask['kind'], dueAt: string, repeatRule: ScheduledTask['repeat_rule'], priority: number) => api<ScheduledTask>('/scheduled-tasks', { method: 'POST', ...json({ goal, kind, due_at: dueAt, repeat_rule: repeatRule, priority }) })
export const scheduledTaskAction = (id: string, action: 'pause' | 'resume') => api<ScheduledTask>(`/scheduled-tasks/${encodeURIComponent(id)}/${action}`, { method: 'POST' })
export const deleteScheduledTask = (id: string) => api<void>(`/scheduled-tasks/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const listProjects = () => api<Project[]>('/projects')
export const registerProject = (path: string) => api<Project>('/projects', { method: 'POST', ...json({ path }) })
export const removeProject = (id: string) => api<void>(`/projects/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const inspectProject = (id: string) => api<ProjectInspection>(`/projects/${encodeURIComponent(id)}/inspect`)
export const listDocuments = () => api<DocumentSummary[]>('/documents')
export const getDocument = (id: string) => api<DocumentDetail>(`/documents/${encodeURIComponent(id)}`)

export type PersonalTask = { id: string; title: string; notes: string; priority: number; due_at: string | null; completed_at: string | null }
export type Reminder = { id: string; title: string; description: string; due_at: string; repeat_rule: 'none' | 'daily' | 'weekly'; status: string }
export type Notice = { id: number; kind: string; title: string; body: string; task_id: string | null; reminder_id: string | null; seen_at: string | null; created_at?: string }
export type AppSettings = { notifications_enabled: boolean; quiet_mode: boolean; voice_auto_speak: boolean; voice_input_enabled?: boolean; voice_output_enabled?: boolean; voice_hands_free?: boolean; voice_rate: number; voice_name: string; companion_visible: boolean; task_concurrency: number; agent_queue_enabled: boolean; model: string | null; ai_provider?: 'groq'; groq_model?: string; groq_fallback_model?: string | null; groq_daily_requests?: number | null; groq_daily_tokens?: number | null; groq_configured: boolean; groq_status?: GroqStatus; tavily_status?: ProviderResult; workspace: string; projects_root: string } & ExtraSettings
export type ExtraSettings = { proactivity_mode?: 'quiet' | 'assistant' | 'proactive'; memory_suggestions?: boolean; notify_completion?: boolean; notify_approval?: boolean; notify_errors?: boolean; daily_summary?: boolean; summary_time?: string; quiet_start?: string; quiet_end?: string; default_project_id?: string | null; default_priority?: number }
export type Overview = { personal_tasks: PersonalTask[]; reminders: Reminder[]; active_agent_tasks: AgentTask[]; recent_agent_tasks?: AgentTask[]; pending_approvals: number; recent_documents: DocumentSummary[]; projects: Project[]; notifications: Notice[] }
export const getOverview = () => api<Overview>('/overview')
export const listPersonalTasks = () => api<PersonalTask[]>('/personal-tasks')
export const addPersonalTask = (title: string, notes: string, priority: number, dueAt: string | null) => api<PersonalTask>('/personal-tasks', { method: 'POST', ...json({ title, notes, priority, due_at: dueAt }) })
export const editPersonalTask = (id: string, title: string, notes: string, priority: number, dueAt: string | null) => api<PersonalTask>(`/personal-tasks/${id}`, { method: 'PUT', ...json({ title, notes, priority, due_at: dueAt }) })
export const setPersonalTaskDone = (id: string, done: boolean) => api<PersonalTask>(`/personal-tasks/${id}/done`, { method: 'POST', ...json({ done }) })
export const removePersonalTask = (id: string) => api<void>(`/personal-tasks/${id}`, { method: 'DELETE' })
export const listReminders = () => api<Reminder[]>('/reminders')
export const addReminder = (title: string, description: string, dueAt: string, repeatRule: Reminder['repeat_rule']) => api<Reminder>('/reminders', { method: 'POST', ...json({ title, description, due_at: dueAt, repeat_rule: repeatRule }) })
export const snoozeReminder = (id: string) => api<Reminder>(`/reminders/${id}/snooze`, { method: 'POST', ...json({ minutes: 10 }) })
export const completeReminder = (id: string) => api<Reminder>(`/reminders/${id}/complete`, { method: 'POST' })
export const removeReminder = (id: string) => api<void>(`/reminders/${id}`, { method: 'DELETE' })
export const listNotifications = () => api<Notice[]>('/notifications')
export const markNotificationSeen = (id: number) => api<{ seen: boolean }>(`/notifications/${id}/seen`, { method: 'POST' })
export const getSettings = () => api<AppSettings>('/settings')
export const saveSettings = (data: AppSettings) => api<AppSettings>('/settings', { method: 'PUT', ...json(data) })
export type ProviderResult = { state: string; credential_configured?: boolean; fallback_available?: boolean; fallback_used?: boolean; message?: string; model?: string; provider_code?: string; http_status?: number; checked_at?: string; retry_at?: number; retry_after?: number; last_check?: ProviderResult; search_fallback?: { provider?: string | null; state: string; credential_configured?: boolean; retry_at?: number | null } }
export type GroqStatus = ProviderResult & {
  fallback_model?: string;
  budget?: { requests: number; tokens: number; reported_tokens: number; remaining_requests: number;
    remaining_tokens: number; request_limit: number; token_limit: number; estimated_cost_usd: string;
    resets_at: number; retry_at: number | null }
}
export const getProviderStatus = () => api<{ groq: GroqStatus; tavily: ProviderResult; searxng?: ProviderResult }>('/providers/status')
export const checkProvider = (provider: 'groq' | 'tavily') => api<ProviderResult>('/providers/check', { method: 'POST', ...json({ provider }) })
export const disconnectProvider = (provider: 'groq') => api<ProviderResult>(`/providers/${provider}/credential`, { method: 'DELETE' })
export const useEnvironmentProvider = (provider: 'groq') => api<ProviderResult>(`/providers/${provider}/environment`, { method: 'POST' })
export type WorkingProfile = { name: string; goals: string; work: string; skills: string; communication: 'balanced' | 'concise' | 'detailed'; working_hours: string; priorities: string; tools: string; boundaries: string; expectations: string; autonomy: ProjectAutonomy; use_context: boolean; onboarded: boolean }
export const getProfile = () => api<WorkingProfile>('/profile')
export const saveProfile = (profile: WorkingProfile) => api<WorkingProfile>('/profile', { method: 'PUT', ...json(profile) })
export const resetProfile = () => api<WorkingProfile>('/profile?confirm=true', { method: 'DELETE' })
export const getDiagnostics = () => api<{backend: string; database: string; schema_version: number; app_version: string; providers: {groq: GroqStatus; tavily: ProviderResult}; task_counts: Record<string, number>; desktop: boolean; queue_enabled: boolean}>('/diagnostics')
export type UsageDay = { day: string; requests: number; reported_tokens: number; tracked_tokens: number; estimated_cost_usd: number }
export const getUsageHistory = () => api<UsageDay[]>('/providers/usage')
export const testNotification = () => api<{desktop_enabled: boolean}>('/notifications/test', { method: 'POST' })
export const editReminder = (id: string, title: string, description: string, dueAt: string, repeatRule: Reminder['repeat_rule']) => api<Reminder>(`/reminders/${id}`, { method: 'PUT', ...json({title, description, due_at: dueAt, repeat_rule: repeatRule}) })

export async function sendChat(message: string, history: ChatMessage[]): Promise<string> {
  let response: Response
  try {
    response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, history: history.slice(-20) }),
    })
  } catch {
    throw new Error('Can’t reach Cado’s backend. Make sure the Python server is running.')
  }
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = typeof data === 'object' && data !== null && 'detail' in data ? data.detail : null
    throw new Error(typeof detail === 'string' ? neutralAIText(detail) : 'Something went wrong. Please try again.')
  }
  if (typeof data !== 'object' || data === null || !('reply' in data) || typeof data.reply !== 'string') {
    throw new Error('Cado received an invalid response from the backend.')
  }
  return data.reply
}

export type ScreenshotPreview = { preview_id: string; source: string; destination: string; files: { name: string; target: string }[] }
export const previewScreenshots = (destination: string) => api<ScreenshotPreview>('/organizer/screenshots/preview', { method: 'POST', ...json({ destination }) })
export const queueScreenshots = (preview_id: string) => api<AgentTask>('/organizer/screenshots/tasks', { method: 'POST', ...json({ preview_id }) })

export type MacStatus = { available: boolean; accessibility: boolean; event_posting?: boolean | null; identity?: { pid?: number; bundle_id?: string; bundle_path?: string; executable_path?: string; signature?: string; signer?: string; signing_identifier?: string; team_id?: string; code_hash?: string; designated_requirement?: string } | null; frontmost?: import('./macGoals').MacApp | null; last_app?: import('./macGoals').MacApp | null; apps: {id:import('./macGoals').MacApp; name:string}[] }
export const getMacStatus = () => api<MacStatus>('/mac/status')
export const runMacCommand = (app: import('./macGoals').MacApp, action: NonNullable<import('./macGoals').MacIntent['action']>, args: Record<string,string>, requestId: string) =>
  api<AgentTask>('/mac/commands', { method:'POST', ...json({app, action, arguments:args, request_id: requestId}) })

export type LocalSearchSettings = { provider: 'searxng' | 'tavily'; endpoint: string; tavily_fallback: boolean; direct_free_fallback: boolean; auto_start: boolean; cache_hours: number; daily_requests: number; task_searches: number; language: string }
export type SearchCacheStatus = { searches: number; pages: number; bytes: number; requests_today: number; requests_this_month?: number; monthly_limit?: number }
export type LocalSearchStartup = { state: string; message: string; managed: boolean; starting: boolean }
export type LocalSearchState = { settings: LocalSearchSettings; cache: SearchCacheStatus; startup?: LocalSearchStartup }
export type SearchResult = {title: string; url: string; snippet?: string; engines?: string[]}
export const getLocalSearchSettings = () => api<LocalSearchState>('/providers/search/settings')
export const saveLocalSearchSettings = (settings: LocalSearchSettings) => api<LocalSearchState>('/providers/search/settings', {method: 'PUT', ...json(settings)})
export const clearLocalSearchCache = () => api<SearchCacheStatus>('/providers/search/cache', {method: 'DELETE'})
export const checkLocalSearchHealth = () => api<ProviderResult>('/providers/search/health')
export const testLocalSearch = (query: string) => api<ProviderResult & {results?: SearchResult[]; result_count?: number}>('/providers/check', {method:'POST', ...json({provider:'searxng',query})})

export const getLocalSearchStartup = () => api<LocalSearchStartup>('/providers/search/startup')
export const startLocalSearch = () => api<LocalSearchStartup>('/providers/search/start', {method: 'POST'})
