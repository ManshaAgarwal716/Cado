import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import TaskCenter from '../components/TaskCenter'
import Planner from '../components/Planner'
import SettingsPage from '../components/SettingsPage'
import MemoryPage from '../components/MemoryPage'
import DocumentsPage from '../components/DocumentsPage'
import Companion from '../components/Companion'
import { appFetch, emptyOverview, json, settings } from './helpers'

const baseTask = { id:'task-1', kind:'general', goal:'Calculate a result', status:'pending', plan:[], current_step:'', result:'', error:'', tool_calls:0, project_id:null, priority:2, attempts:0, started_at:null, created_at:'2026-01-01T00:00:00Z', updated_at:'2026-01-01T00:00:00Z', completed_at:null }
const detail = (status = 'pending') => ({ ...baseTask, status, events:[], approvals:[], sources:[], documents:[], changes:[] })

it('clears the companion connection error after the backend recovers', async () => {
  let requests = 0
  appFetch(path => path === '/api/overview' ? (++requests === 1 ? json({ detail: 'Unavailable' }, 503) : json(emptyOverview)) : undefined)
  render(<Companion/>)
  expect(await screen.findByText('Backend unavailable')).toBeInTheDocument()
  expect(await screen.findByText('Here when you need me', {}, { timeout: 6500 })).toBeInTheDocument()
}, 8000)

it('creates an agent task and cancels the selected task', async () => {
  let task = detail()
  const calls: string[] = []
  appFetch((path, options) => {
    if (path === '/api/tasks' && options?.method === 'POST') { calls.push('create'); return json(baseTask, 201) }
    if (path === '/api/tasks') return json([baseTask])
    if (path === '/api/tasks/task-1') return json(task)
    if (path === '/api/tasks/task-1/cancel') { calls.push('cancel'); task = detail('cancelled'); return json(task) }
    return undefined
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  const user = userEvent.setup()
  render(<TaskCenter mode="all"/>)
  await user.type(screen.getByRole('textbox', { name: 'Task goal' }), 'Calculate a result')
  await user.click(screen.getByRole('button', { name: /Start task/ }))
  expect(await screen.findByText('Calculate a result', { selector: 'h2' })).toBeInTheDocument()
  await user.click(screen.getByTitle('Cancel'))
  await waitFor(() => expect(screen.getByText('cancelled', { selector: '.task-state' })).toBeInTheDocument())
  expect(calls).toEqual(['create','cancel'])
})

it('shows a real approval request and sends the approved decision', async () => {
  const requested = { id:'approval-1', task_id:'task-1', tool_name:'apply_change', arguments:{ change_id:'change-1' }, status:'pending' }
  let task = { ...detail('awaiting_approval'), approvals:[requested] }
  let approved = false
  appFetch((path, options) => {
    if (path === '/api/tasks') return json([baseTask])
    if (path === '/api/tasks/task-1') return json(task)
    if (path === '/api/approvals/approval-1/decision') { approved = JSON.parse(String(options?.body)).approve; task = { ...task, approvals:[{ ...requested, status:'approved' }] }; return json(task) }
    return undefined
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  const user = userEvent.setup()
  render(<TaskCenter mode="all"/>)
  await user.click(await screen.findByRole('button', { name: /Calculate a result/ }))
  expect(await screen.findByText('Approval needed')).toBeInTheDocument()
  expect(screen.getByText(/change-1/)).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Approve action' }))
  await waitFor(() => expect(approved).toBe(true))
})

it('creates a browser task and shows its verified page state', async () => {
  const browserTask = { ...baseTask, kind:'browser', goal:'Inspect a public form' }
  const browserDetail = { ...detail('running'), ...browserTask, events:[{ id:1, kind:'tool_result', summary:'browser_open finished', detail:{ tool:'browser_open', result:{ url:'https://example.com/form', title:'Example form', text:'Visible form text' } }, created_at:'2026-01-01T00:00:00Z' }] }
  let submittedKind = ''
  appFetch((path, options) => {
    if (path === '/api/tasks' && options?.method === 'POST') { submittedKind = JSON.parse(String(options.body)).kind; return json(browserTask, 201) }
    if (path === '/api/tasks') return json([browserTask])
    if (path === '/api/tasks/task-1') return json(browserDetail)
    return undefined
  })
  const user = userEvent.setup()
  render(<TaskCenter mode="all"/>)
  await user.selectOptions(screen.getByRole('combobox', { name: 'Task type' }), 'browser')
  await user.type(screen.getByRole('textbox', { name: 'Task goal' }), 'Inspect a public form')
  await user.click(screen.getByRole('button', { name: /Start task/ }))
  await waitFor(() => expect(submittedKind).toBe('browser'))
  expect(await screen.findByText('Managed browser')).toBeInTheDocument()
  expect(screen.getByText(/https:\/\/example.com\/form/)).toBeInTheDocument()
})

it('schedules an agent goal and pauses the recurring schedule', async () => {
  let scheduled: Record<string, unknown>[] = []
  appFetch((path, options) => {
    if (path === '/api/scheduled-tasks' && options?.method === 'POST') {
      const body = JSON.parse(String(options.body))
      scheduled = [{ id:'schedule-1', ...body, status:'active', last_task_id:null }]
      return json(scheduled[0], 201)
    }
    if (path === '/api/scheduled-tasks') return json(scheduled)
    if (path === '/api/scheduled-tasks/schedule-1/pause') { scheduled = [{ ...scheduled[0], status:'paused' }]; return json(scheduled[0]) }
    return undefined
  })
  const user = userEvent.setup()
  render(<TaskCenter mode="all"/>)
  await user.type(screen.getByRole('textbox', { name:'Task goal' }), 'Summarize my project')
  await user.type(screen.getByLabelText('Run at'), '2027-01-03T09:30')
  await user.selectOptions(screen.getByLabelText('Repeat schedule'), 'daily')
  await user.click(screen.getByRole('button', { name:'Schedule goal' }))
  expect(await screen.findByText('Summarize my project')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name:'Pause' }))
  expect(await screen.findByText(/general · paused/)).toBeInTheDocument()
})

it('saves an explicit task correction', async () => {
  let correction = ''
  const completed = { ...detail('completed'), feedback:[] }
  appFetch((path, options) => {
    if (path === '/api/tasks') return json([baseTask])
    if (path === '/api/tasks/task-1') return json(completed)
    if (path === '/api/tasks/task-1/feedback') { correction = JSON.parse(String(options?.body)).correction; return json({ id:'f1', correction }) }
    return undefined
  })
  const user = userEvent.setup()
  render(<TaskCenter mode="all"/>)
  await user.click(await screen.findByRole('button', { name:/Calculate a result/ }))
  await user.type(await screen.findByRole('textbox', { name:'Task correction' }), 'Use shorter steps')
  await user.click(screen.getByRole('button', { name:'Not helpful' }))
  await waitFor(() => expect(correction).toBe('Use shorter steps'))
})

it('opens persisted verification evidence for a completed task', async () => {
  appFetch(path => {
    if (path === '/api/tasks') return json([{ ...baseTask, status:'completed' }])
    if (path === '/api/tasks/task-1') return json(detail('completed'))
    if (path === '/api/tasks/task-1/evidence') return json({
      outcome:'verified', verification:{ passed:true, reason:'' }, actions:[{ event_id:1, tool:'run_tests' }],
      checks:[{ event_id:1, command:'python -m pytest -q', exit_code:0, passed:true }],
      claims:[], documents:[], errors:[], limitations:[], model_usage:[],
    })
    return undefined
  })
  const user = userEvent.setup()
  render(<TaskCenter mode="all"/>)
  await user.click(await screen.findByRole('button', { name:/Calculate a result/ }))
  await user.click(await screen.findByRole('button', { name:'View evidence' }))
  expect(await screen.findByText('python -m pytest -q · Passed · exit 0')).toBeInTheDocument()
})

it('pauses a real active agent task from the companion', async () => {
  let paused = false
  appFetch((path) => {
    if (path === '/api/overview') return json({ personal_tasks:[], reminders:[], active_agent_tasks:[{ ...baseTask, status:paused ? 'paused' : 'running', goal:'Research a topic' }], pending_approvals:0, recent_documents:[], projects:[], notifications:[] })
    if (path === '/api/tasks/task-1/pause') { paused = true; return json({ ...baseTask, status:'paused' }) }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  await user.click(await screen.findByRole('button', { name:'Pause' }))
  await waitFor(() => expect(paused).toBe(true))
  expect(await screen.findByRole('button', { name:'Resume' })).toBeInTheDocument()
})

it('creates and completes a personal task, then creates a reminder', async () => {
  let personal: unknown[] = []
  let reminders: unknown[] = []
  appFetch((path, options) => {
    if (path === '/api/personal-tasks' && options?.method === 'POST') { const data = JSON.parse(String(options.body)); personal = [{ id:'p1', ...data, completed_at:null }]; return json(personal[0], 201) }
    if (path === '/api/personal-tasks') return json(personal)
    if (path === '/api/personal-tasks/p1/done') { personal = [{ ...(personal[0] as object), completed_at:'2026-01-01T00:00:00Z' }]; return json(personal[0]) }
    if (path === '/api/reminders' && options?.method === 'POST') { const data = JSON.parse(String(options.body)); reminders = [{ id:'r1', ...data, status:'pending' }]; return json(reminders[0], 201) }
    if (path === '/api/reminders') return json(reminders)
    return undefined
  })
  const user = userEvent.setup()
  render(<Planner/>)
  await user.type(screen.getByRole('textbox', { name: 'Task title' }), 'Read chapter')
  await user.click(screen.getByRole('button', { name: 'Add task' }))
  expect(await screen.findByText('Read chapter')).toBeInTheDocument()
  await user.click(screen.getByRole('checkbox', { name: 'Complete Read chapter' }))
  await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Complete Read chapter' })).toBeChecked())
  await user.type(screen.getByRole('textbox', { name: 'Reminder title' }), 'Take a break')
  await user.type(screen.getByLabelText('Reminder time'), '2026-12-26T09:30')
  await user.click(screen.getByRole('button', { name: 'Set reminder' }))
  expect(await screen.findByText('Take a break')).toBeInTheDocument()
})

it('checks provider status and saves notification preferences', async () => {
  let saved: unknown = null
  appFetch((path, options) => {
    if (path === '/api/settings' && options?.method === 'PUT') { saved = JSON.parse(String(options.body)); return json({ ...settings, ...(saved as object) }) }
    if (path === '/api/settings') return json(settings)
    if (path === '/api/providers/check') return json({ state:'missing_key', message:'Connect the AI engine in Settings.' })
    return undefined
  })
  const user = userEvent.setup()
  render(<SettingsPage/>)
  await user.click(await screen.findByRole('button', { name: 'AI & providers' }))
  expect(screen.queryByText(/Groq/i)).toBeNull()
  await user.click(await screen.findByRole('button', { name: 'Check AI Engine' }))
  expect(await screen.findByText('Connect the AI engine in Settings.')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Notifications' }))
  await user.click(screen.getByRole('checkbox', { name: /Quiet mode/ }))
  await user.click(screen.getByRole('button', { name: 'Save preferences' }))
  await waitFor(() => expect((saved as { quiet_mode: boolean }).quiet_mode).toBe(true))
})

it('tests Tavily in Settings without showing credential management', async () => {
  const requested: string[] = []
  appFetch((path, options) => {
    if (path === '/api/providers/check') {
      requested.push(JSON.parse(String(options?.body)).provider)
      return json({state:'healthy', message:'Tavily keyless Search and Extract returned usable results.'})
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<SettingsPage/>)
  await user.click(await screen.findByRole('button', {name:'Integrations'}))
  expect(screen.getByRole('heading', {name:'Tavily'})).toBeInTheDocument()
  expect(screen.queryByRole('button', {name:'Key setup instructions'})).not.toBeInTheDocument()
  expect(screen.queryByRole('button', {name:'Disconnect'})).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', {name:'Check Tavily'}))
  expect(await screen.findByText('Tavily keyless Search and Extract returned usable results.')).toBeInTheDocument()
  expect(requested).toEqual(['tavily'])
})

it('saves a memory and opens a real stored report', async () => {
  let memories: unknown[] = []
  appFetch((path, options) => {
    if (path === '/api/memories' && options?.method === 'POST') { memories = [{ id:'m1', ...JSON.parse(String(options.body)), source:'manual', created_at:'2026-01-01T00:00:00Z' }]; return json(memories[0], 201) }
    if (path.startsWith('/api/memories') && !path.includes('proposals')) return json(memories)
    if (path === '/api/documents') return json([{ id:'d1', task_id:'t1', name:'Research report', kind:'markdown', created_at:'2026-01-01T00:00:00Z' }])
    if (path === '/api/documents/d1') return json({ id:'d1', task_id:'t1', name:'Research report', kind:'markdown', created_at:'2026-01-01T00:00:00Z', path:'/tmp/report.md', content:'# Real report' })
    return undefined
  })
  const user = userEvent.setup()
  const view = render(<MemoryPage onPendingChange={() => {}}/>)
  await user.click(await screen.findByRole('button', { name: /Add your first memory/ }))
  await user.type(screen.getByRole('textbox', { name: /What should Cado remember/ }), 'I prefer concise answers')
  await user.click(screen.getByRole('button', { name: 'Save memory' }))
  expect(await screen.findByText('I prefer concise answers')).toBeInTheDocument()
  view.rerender(<DocumentsPage/>)
  await user.click(await screen.findByRole('button', { name: /Research report/ }))
  expect(await screen.findByText('# Real report')).toBeInTheDocument()
})

it('runs a companion goal directly through the task queue', async () => {
  let body: Record<string, unknown> | undefined
  appFetch((path, options) => {
    if (path === '/api/overview') return json({ personal_tasks:[], reminders:[], active_agent_tasks:body ? [baseTask] : [], pending_approvals:0, recent_documents:[], projects:[], notifications:[] })
    if (path === '/api/tasks' && options?.method === 'POST') {
      body = JSON.parse(String(options.body))
      return json(baseTask, 201)
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  await user.type(screen.getByRole('textbox', { name:'Quick prompt' }), 'Calculate a result')
  await user.click(screen.getByRole('button', { name:'Run task' }))
  await waitFor(() => expect(body).toMatchObject({ goal:'Calculate a result', kind:'general' }))
  expect(await screen.findByRole('button', { name:'Calculate a result' })).toBeInTheDocument()
})

it('reviews then actually queues the exact screenshot command from the companion', async () => {
  let inspected = false
  let queued = false
  appFetch((path, options) => {
    if (path === '/api/overview') return json({ personal_tasks:[], reminders:[], active_agent_tasks:[], pending_approvals:0, recent_documents:[], projects:[], notifications:[] })
    if (path === '/api/organizer/screenshots/preview') {
      inspected = true
      expect(JSON.parse(String(options?.body))).toEqual({ destination:'ss' })
      return json({ preview_id:'preview-1', source:'/Users/test/Desktop', destination:'/Users/test/Desktop/ss', files:[{ name:'Screenshot A.png', target:'Screenshot A.png' }] })
    }
    if (path === '/api/organizer/screenshots/tasks') {
      queued = true
      expect(JSON.parse(String(options?.body))).toEqual({ preview_id:'preview-1' })
      return json({ ...baseTask, goal:'Organize Desktop screenshots into ss' }, 201)
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  await user.type(screen.getByRole('textbox', { name:'Quick prompt' }), 'modify my desktop and create a ss folder and put all ss there')
  await user.click(screen.getByRole('button', { name:'Run task' }))
  expect(inspected).toBe(false)
  expect(queued).toBe(false)
  await user.click(screen.getByRole('button', { name:'Inspect Desktop screenshots' }))
  expect(await screen.findByText('/Users/test/Desktop/ss')).toBeInTheDocument()
  expect(queued).toBe(false)
  await user.click(screen.getByRole('button', { name:'Move 1 screenshot' }))
  await waitFor(() => expect(queued).toBe(true))
  expect(await screen.findByRole('button', { name:'Organize Desktop screenshots into ss' })).toBeInTheDocument()
})

it('does not pin a screenshot-specific shortcut and asks scope for a generic personal file goal', async () => {
  let body: Record<string, unknown> | undefined
  appFetch((path, options) => {
    if (path === '/api/overview') return json({ personal_tasks:[], reminders:[], active_agent_tasks:[], pending_approvals:0, recent_documents:[], projects:[], notifications:[] })
    if (path === '/api/tasks' && options?.method === 'POST') {
      body = JSON.parse(String(options.body))
      return json({ ...baseTask, goal:'Create a folder named College on my Desktop' }, 201)
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  expect(screen.queryByRole('button', { name:'Organize Desktop screenshots' })).toBeNull()
  await user.type(screen.getByRole('textbox', { name:'Quick prompt' }), 'Create a folder named College on my Desktop')
  await user.click(screen.getByRole('button', { name:'Run task' }))
  expect(body).toBeUndefined()
  expect(await screen.findByText('Allow desktop access for this goal?')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name:'Allow and start' }))
  await waitFor(() => expect(body).toMatchObject({ kind:'general', local_location:'desktop', local_delivery:'changes' }))
})

it('routes a research goal automatically from the companion', async () => {
  let body: Record<string, unknown> | undefined
  appFetch((path, options) => {
    if (path === '/api/overview') return json({ personal_tasks:[], reminders:[], active_agent_tasks:[], pending_approvals:0, recent_documents:[], projects:[], notifications:[] })
    if (path === '/api/tasks' && options?.method === 'POST') {
      body = JSON.parse(String(options.body))
      return json({ ...baseTask, kind:'research', goal:'Research AI internships' }, 201)
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  await user.type(screen.getByRole('textbox', { name:'Quick prompt' }), 'Research AI internships')
  await user.click(screen.getByRole('button', { name:'Run task' }))
  await waitFor(() => expect(body).toMatchObject({ kind:'research', goal:'Research AI internships' }))
})

it('runs an exact Mac shortcut from the companion after selecting its application', async () => {
  let command: Record<string, unknown> | undefined
  appFetch((path, options) => {
    if (path === '/api/mac/status') return json({available:true,accessibility:true,frontmost:'textedit',apps:[{id:'textedit',name:'TextEdit'},{id:'finder',name:'Finder'}]})
    if (path === '/api/mac/commands') {
      command = JSON.parse(String(options?.body))
      return json({ ...baseTask, goal:'Copy in TextEdit' },201)
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  await user.type(screen.getByRole('textbox',{name:'Quick prompt'}),'Press Command C in TextEdit')
  await user.click(screen.getByRole('button',{name:'Run task'}))
  expect(command).toBeUndefined()
  await user.click(await screen.findByRole('button',{name:'Allow and run'}))
  await waitFor(() => expect(command).toMatchObject({app:'textedit', action:'shortcut',arguments:{shortcut:'copy'}}))
  expect(await screen.findByRole('button',{name:'Copy in TextEdit'})).toBeInTheDocument()
})

it('explains missing Mac Accessibility permission and prevents sending keys', async () => {
  const { default: MacControlPanel } = await import('../components/MacControlPanel')
  appFetch(path => path === '/api/mac/status' ? json({available:true,accessibility:false,apps:[{id:'finder',name:'Finder'}]}) : undefined)
  render(<MacControlPanel intent={{goal:'Press Escape',app:'finder',action:'shortcut',arguments:{shortcut:'escape'}}} onClose={() => {}} onQueued={() => {}}/>)
  expect(await screen.findByText(/macOS Accessibility permission is required/)).toBeInTheDocument()
  expect(screen.getByRole('button',{name:'Allow and run'})).toBeDisabled()
})

it('configures local search and verifies a live query without credential controls', async () => {
  let saved: { endpoint?: string } | undefined
  const requested: string[] = []
  appFetch((path, options) => {
    if (path === '/api/providers/search/settings' && options?.method === 'PUT') {
      saved = JSON.parse(String(options.body))
      return json({settings:saved,cache:{searches:0,pages:0,bytes:0,requests_today:0}})
    }
    if (path === '/api/providers/search/health') return json({state:'healthy',message:'Local search service is running.'})
    if (path === '/api/providers/check') {
      const body = JSON.parse(String(options?.body))
      requested.push(body.provider)
      return json({state:'healthy',message:'Local search returned genuine public results.',results:[{title:'Python docs',url:'https://docs.python.org/3/',engines:['cado mwmbl']}]})
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<SettingsPage/>)
  await user.click(await screen.findByRole('button',{name:'Integrations'}))
  expect(await screen.findByRole('heading',{name:'Free local search'})).toBeInTheDocument()
  const endpoint = await screen.findByRole('textbox',{name:'Local endpoint'})
  await user.clear(endpoint)
  await user.type(endpoint,'http://127.0.0.1:8890')
  await user.click(screen.getByRole('button',{name:'Save search settings'}))
  await waitFor(() => expect(saved?.endpoint).toBe('http://127.0.0.1:8890'))
  await user.click(screen.getByRole('button',{name:'Check service'}))
  expect(await screen.findByText('Local search service is running.')).toBeInTheDocument()
  await user.click(screen.getByRole('button',{name:'Test live query'}))
  expect(await screen.findByRole('link',{name:/Python docs/})).toBeInTheDocument()
  expect(requested).toEqual(['searxng'])
})

it('shows automatic search startup and can retry it from Settings', async () => {
  let starts = 0
  appFetch((path, options) => {
    if (path === '/api/providers/search/settings') return json({settings:{provider:'searxng',endpoint:'http://127.0.0.1:8888',tavily_fallback:false,direct_free_fallback:true,auto_start:true,cache_hours:6,daily_requests:30,task_searches:5,language:'en'},cache:{searches:0,pages:0,bytes:0,requests_today:0},startup:{state:'unavailable',managed:true,starting:false,message:'Docker needs to start.'}})
    if (path === '/api/providers/search/start' && options?.method === 'POST') {
      starts += 1
      return json({state:'healthy',managed:true,starting:false,message:'Local search is running.'})
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<SettingsPage/>)
  await user.click(await screen.findByRole('button',{name:'Integrations'}))
  expect(await screen.findByRole('checkbox',{name:'Start local search when Cado opens'})).toBeChecked()
  expect(screen.getByText('Docker needs to start.')).toBeInTheDocument()
  await user.click(screen.getByRole('button',{name:'Start local search'}))
  expect(await screen.findByText('Local search is running.')).toBeInTheDocument()
  expect(starts).toBe(1)
})

it('keeps the newly submitted companion goal visible even when an older task needs input', async () => {
  const waiting = {...baseTask,id:'waiting-old',goal:'Earlier clarification',status:'awaiting_input'}
  const research = {...baseTask,id:'research-new',goal:'Research Python dictionaries',kind:'research',status:'running',current_step:'Collecting sources'}
  let queued = false
  appFetch((path, options) => {
    if (path === '/api/overview') return json({personal_tasks:[],reminders:[],active_agent_tasks:queued ? [waiting,research] : [waiting],pending_approvals:0,recent_documents:[],projects:[],notifications:[]})
    if (path === '/api/tasks' && options?.method === 'POST') { queued=true; return json(research,201) }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  expect(await screen.findByRole('button',{name:'Earlier clarification'})).toBeInTheDocument()
  await user.type(screen.getByRole('textbox',{name:'Quick prompt'}),'Research Python dictionaries')
  await user.click(screen.getByRole('button',{name:'Run task'}))
  expect(await screen.findByRole('button',{name:'Research Python dictionaries'})).toBeInTheDocument()
  expect(screen.getByText('Collecting sources')).toBeInTheDocument()
})

it('routes a referenced research report filename to the requested general execution task', async () => {
  let body: Record<string, unknown> | undefined
  appFetch((path, options) => {
    if (path === '/api/tasks' && options?.method === 'POST') {
      body = JSON.parse(String(options.body)); return json(baseTask,201)
    }
    return undefined
  })
  const user = userEvent.setup()
  render(<Companion/>)
  const goal = 'Read reports/python-3-dictionaries-research-report.md. Save a Markdown practice exercise.'
  await user.type(screen.getByRole('textbox',{name:'Quick prompt'}),goal)
  await user.click(screen.getByRole('button',{name:'Run task'}))
  await waitFor(() => expect(body).toMatchObject({goal,kind:'general'}))
})

it('shows automatic continuation and the next attempt for a deferred companion task', async () => {
  const deferred = {...baseTask, id:'deferred', status:'pending', goal:'Research later', current_step:'Waiting for provider capacity', provider_resume_at: Date.now() / 1000 + 60}
  appFetch(path => {
    if (path === '/api/overview') return json({personal_tasks:[],reminders:[],active_agent_tasks:[deferred],pending_approvals:0,recent_documents:[],projects:[],notifications:[]})
    return undefined
  })
  render(<Companion/>)
  expect(await screen.findByText('Task saved · resumes automatically')).toBeInTheDocument()
  expect(screen.getByText(/Next attempt/)).toBeInTheDocument()
  expect(screen.queryByRole('button', {name:'Resume'})).not.toBeInTheDocument()
})
