import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import App from '../App'
import { appFetch, sse } from './helpers'

const conversation = { id: 'c1', title: 'Hello Cado', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', messages: [{role:'user',content:'Hello'},{role:'assistant',content:'Hi there'}] }

describe('chat', () => {
  it('shows streamed text and persists the completed exchange', async () => {
    const fetchMock = appFetch((path) => path.endsWith('/messages/stream') ? sse([['delta',{text:'Hi '}],['delta',{text:'there'}],['done',{conversation}]]) : undefined)
    const user = userEvent.setup()
    render(<App/>)
    await user.click(screen.getByRole('button', { name: 'Chat' }))
    await user.type(screen.getByRole('textbox', { name: 'Message Cado' }), 'Hello')
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    expect(await screen.findByText('Hi there')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/messages/stream'))).toBe(true)
  })

  it('stops a request, restores the draft, and shows an honest error', async () => {
    appFetch((path, options) => path.endsWith('/messages/stream') ? new Promise<Response>((_, reject) => options?.signal?.addEventListener('abort', () => reject(new DOMException('Stopped', 'AbortError')))) : undefined)
    const user = userEvent.setup()
    render(<App/>)
    await user.click(screen.getByRole('button', { name: 'Chat' }))
    await user.type(screen.getByRole('textbox', { name: 'Message Cado' }), 'Please wait')
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    await user.click(screen.getByRole('button', { name: 'Stop generation' }))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message Cado' })).toHaveValue('Please wait'))
    expect(screen.getByRole('alert')).toHaveTextContent('Generation stopped')
  })

  it('reports backend disconnection', async () => {
    appFetch(path => path.includes('/api/health') || path.includes('/api/conversations') ? Promise.reject(new TypeError('offline')) : undefined)
    render(<App/>)
    expect(await screen.findByText('Backend offline')).toBeInTheDocument()
  })
})

it('routes a voice transcript requesting Command V to the real Mac command endpoint', async () => {
  const { json } = await import('./helpers')
  let command: Record<string, unknown> | undefined
  appFetch((path, options) => {
    if (path === '/api/mac/status') return json({available:true,accessibility:true,apps:[{id:'textedit',name:'TextEdit'}]})
    if (path === '/api/mac/commands') {
      command = JSON.parse(String(options?.body))
      return json({id:'task-mac-1',kind:'general',goal:'Paste in TextEdit',status:'pending'},201)
    }
    if (path === '/api/tasks/task-mac-1') return json({id:'task-mac-1',kind:'general',goal:'Paste in TextEdit',status:'pending',plan:[],current_step:'',result:'',error:'',tool_calls:0,project_id:null,priority:2,attempts:0,started_at:null,created_at:'2026-01-01T00:00:00Z',updated_at:'2026-01-01T00:00:00Z',completed_at:null,events:[],approvals:[],sources:[],documents:[],changes:[]})
    return undefined
  })
  const user = userEvent.setup()
  render(<App/>)
  await user.click(screen.getByRole('button',{name:'Chat'}))
  await user.click(screen.getByRole('button',{name:'Open voice conversation'}))
  await user.type(screen.getByRole('textbox',{name:'Voice transcript'}),'Press Command V in TextEdit')
  await user.click(screen.getByRole('button',{name:'Send voice message'}))
  expect(command).toBeUndefined()
  await user.click(await screen.findByRole('button',{name:'Allow and run'}))
  await waitFor(() => expect(command).toMatchObject({app:'textedit', action:'shortcut',arguments:{shortcut:'paste'}}))
})
