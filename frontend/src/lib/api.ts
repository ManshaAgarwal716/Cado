export type ChatMessage = { role: 'user' | 'assistant'; content: string }
export type ConversationSummary = { id: string; title: string; created_at: string; updated_at: string }
export type Conversation = ConversationSummary & { messages: (ChatMessage & { created_at: string })[] }

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try { response = await fetch(`/api${path}`, options) }
  catch { throw new Error('Can’t reach Cado’s backend. Make sure the Python server is running.') }
  if (response.status === 204) return undefined as T
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = typeof data === 'object' && data !== null && 'detail' in data ? data.detail : null
    throw new Error(typeof detail === 'string' ? detail : 'Something went wrong. Please try again.')
  }
  return data as T
}

const json = (value: object): RequestInit => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) })

export const listConversations = (query = '') => api<ConversationSummary[]>(`/conversations?q=${encodeURIComponent(query)}`)
export const getConversation = (id: string) => api<Conversation>(`/conversations/${encodeURIComponent(id)}`)
export const postMessage = (message: string, id?: string) => api<Conversation>(id ? `/conversations/${encodeURIComponent(id)}/messages` : '/conversations/messages', { method: 'POST', ...json({ message }) })
export const renameConversation = (id: string, title: string) => api<Conversation>(`/conversations/${encodeURIComponent(id)}`, { method: 'PATCH', ...json({ title }) })
export const deleteConversation = (id: string) => api<void>(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const getHealth = () => api<{ status: string }>('/health')

export type MemoryCategory = 'preference' | 'personal' | 'project' | 'goal' | 'workflow' | 'fact' | 'summary'
export type MemoryInput = { content: string; category: MemoryCategory; importance: number; tags: string[] }
export type Memory = MemoryInput & { id: string; source: string; created_at: string; updated_at: string }
export type MemoryProposal = MemoryInput & { id: string; source: string; created_at: string }

export const listMemories = (query = '', category = '') => api<Memory[]>(`/memories?q=${encodeURIComponent(query)}${category ? `&category=${encodeURIComponent(category)}` : ''}`)
export const createMemory = (data: MemoryInput) => api<Memory>('/memories', { method: 'POST', ...json(data) })
export const updateMemory = (id: string, data: MemoryInput) => api<Memory>(`/memories/${encodeURIComponent(id)}`, { method: 'PUT', ...json(data) })
export const deleteMemory = (id: string) => api<void>(`/memories/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const clearMemories = () => api<{ deleted: number }>('/memories/clear', { method: 'POST', ...json({ confirm: 'DELETE ALL MEMORIES' }) })
export const listProposals = () => api<MemoryProposal[]>('/memories/proposals')
export const approveProposal = (id: string, data: MemoryInput) => api<Memory>(`/memories/proposals/${encodeURIComponent(id)}/approve`, { method: 'POST', ...json(data) })
export const rejectProposal = (id: string) => api<void>(`/memories/proposals/${encodeURIComponent(id)}`, { method: 'DELETE' })

export type TaskStatus = 'pending' | 'planning' | 'running' | 'awaiting_approval' | 'paused' | 'completed' | 'failed' | 'cancelled'
export type AgentTask = {
  id: string; kind: 'general' | 'research' | 'coding'; goal: string; status: TaskStatus;
  plan: string[]; current_step: string; result: string; error: string; tool_calls: number;
  project_id: string | null; created_at: string; updated_at: string; completed_at: string | null;
}
export type TaskEvent = { id: number; kind: string; summary: string; detail: Record<string, unknown>; created_at: string }
export type Approval = { id: string; task_id: string; tool_name: string; arguments: Record<string, unknown>; status: string }
export type ResearchSource = { title: string; url: string; snippet: string; content: string; retrieved_at: string }
export type DocumentSummary = { id: string; task_id: string | null; name: string; kind: string; created_at: string }
export type DocumentDetail = DocumentSummary & { path: string; content: string }
export type Change = { id: string; task_id: string; project_id: string; diff: string; status: string; created_at: string }
export type TaskDetail = AgentTask & { events: TaskEvent[]; approvals: Approval[]; sources: ResearchSource[]; documents: DocumentSummary[]; changes: Change[] }
export type Project = { id: string; name: string; path: string; summary: string; created_at: string }
export type ProjectInspection = { name: string; path: string; files: string[]; languages: Record<string, number>; config_and_relevant_files: Record<string, string>; git: { branch: string; status: string } }

export const listTasks = (kind = '') => api<AgentTask[]>(`/tasks${kind ? `?kind=${kind}` : ''}`)
export const getTask = (id: string) => api<TaskDetail>(`/tasks/${encodeURIComponent(id)}`)
export const createTask = (goal: string, kind: AgentTask['kind'], projectId?: string) => api<AgentTask>('/tasks', { method: 'POST', ...json({ goal, kind, project_id: projectId ?? null }) })
export const taskAction = (id: string, action: 'pause' | 'resume' | 'cancel') => api<TaskDetail>(`/tasks/${encodeURIComponent(id)}/${action}`, { method: 'POST' })
export const decideApproval = (id: string, approve: boolean) => api<TaskDetail>(`/approvals/${encodeURIComponent(id)}/decision`, { method: 'POST', ...json({ approve }) })
export const listProjects = () => api<Project[]>('/projects')
export const registerProject = (path: string) => api<Project>('/projects', { method: 'POST', ...json({ path }) })
export const removeProject = (id: string) => api<void>(`/projects/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const inspectProject = (id: string) => api<ProjectInspection>(`/projects/${encodeURIComponent(id)}/inspect`)
export const listDocuments = () => api<DocumentSummary[]>('/documents')
export const getDocument = (id: string) => api<DocumentDetail>(`/documents/${encodeURIComponent(id)}`)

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
    throw new Error(typeof detail === 'string' ? detail : 'Something went wrong. Please try again.')
  }
  if (typeof data !== 'object' || data === null || !('reply' in data) || typeof data.reply !== 'string') {
    throw new Error('Cado received an invalid response from the backend.')
  }
  return data.reply
}
