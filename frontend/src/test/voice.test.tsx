import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import VoiceControls from '../components/VoiceControls'

it('starts only on a microphone press, transcribes, and stops', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  let active = false
  let recognizer: { onresult: ((event: unknown) => void) | null; onend: (() => void) | null } | null = null
  class Recognition {
    continuous = false
    interimResults = false
    onresult: ((event: unknown) => void) | null = null
    onstart: (() => void) | null = null
    onerror = null
    onend: (() => void) | null = null
    start() { active = true; recognizer = this; this.onstart?.() }
    stop() { active = false; this.onend?.() }
  }
  vi.stubGlobal('webkitSpeechRecognition', Recognition)
  const transcript = vi.fn()
  const user = userEvent.setup()
  render(<VoiceControls response="" onTranscript={transcript} busy={false}/> )
  expect(active).toBe(false)
  await user.click(screen.getByRole('button', { name: 'Start voice input' }))
  expect(active).toBe(true)
  expect(screen.getByText(/Listening/)).toBeInTheDocument()
  ;(recognizer as unknown as Recognition).onresult?.({ results: [[{ transcript:'Hello Cado' }]] })
  expect(transcript).toHaveBeenCalledWith('Hello Cado')
  await user.click(screen.getByRole('button', { name: 'Stop listening' }))
  expect(active).toBe(false)
})

it('disables microphone when recognition is unavailable', () => {
  vi.stubGlobal('webkitSpeechRecognition', undefined)
  vi.stubGlobal('SpeechRecognition', undefined)
  render(<VoiceControls response="" onTranscript={() => {}} busy={false}/> )
  expect(screen.getByRole('button', { name: 'Start voice input' })).toBeDisabled()
})

it('plays and stops actual synthesis events', async () => {
  let spoken = false
  let cancelled = false
  class Utterance { text: string; rate = 1; voice = null; onstart: (() => void) | null = null; onend = null; onerror = null; constructor(text: string) { this.text = text } }
  vi.stubGlobal('SpeechSynthesisUtterance', Utterance)
  vi.stubGlobal('speechSynthesis', { getVoices: () => [], speak: (item: Utterance) => { spoken = true; item.onstart?.() }, cancel: () => { cancelled = true }, pause: vi.fn(), resume: vi.fn() })
  const user = userEvent.setup()
  render(<VoiceControls response="Hello from Cado" onTranscript={() => {}} busy={false}/> )
  await user.click(screen.getByRole('button', { name: 'Speak Cado response' }))
  expect(spoken).toBe(true)
  expect(screen.getByText('Speaking')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Stop speaking' }))
  expect(cancelled).toBe(true)
})

it('cleans formatting and keeps long response segments intact', async () => {
  const { cleanSpokenText, speechSegments } = await import('../lib/voice')
  const raw = '## Plan\nUse **Python 3.14** and [docs](https://example.com) [1].\n```py\nprint(1)\n```'
  const spoken = cleanSpokenText(raw)
  expect(spoken).toContain('Python 3.14')
  expect(spoken).toContain('docs')
  expect(spoken).not.toMatch(/https|print\(1\)|\*\*|\[1\]/)
  const text = 'Cado verifies each action. '.repeat(100).trim()
  const segments = speechSegments(text)
  expect(segments.length).toBeGreaterThan(1)
  expect(segments.every(part => part.length <= 420)).toBe(true)
  expect(segments.join(' ')).toBe(text)
})

it('uses the native bridge when Web Speech is unavailable and releases the session on exit', async () => {
  const { act } = await import('@testing-library/react')
  const calls: Array<{action:string; id:string}> = []
  vi.stubGlobal('webkitSpeechRecognition', undefined)
  vi.stubGlobal('SpeechRecognition', undefined)
  vi.stubGlobal('webkit', {messageHandlers:{cado:{postMessage:(message:string) => {
    if (message.startsWith('voice_engine:')) calls.push(JSON.parse(message.slice('voice_engine:'.length)))
  }}}})
  const transcript = vi.fn()
  const user = userEvent.setup()
  const result = render(<VoiceControls response="" onTranscript={transcript} busy={false}/>)
  expect(calls.some(call => call.action === 'start')).toBe(false)
  await user.click(screen.getByRole('button', {name:'Start voice input'}))
  const start = calls.find(call => call.action === 'start')!
  expect(start).toBeDefined()
  act(() => window.dispatchEvent(new CustomEvent('cado-voice',{detail:{id:start.id,kind:'listening'}})))
  expect(screen.getByText(/Listening/)).toBeInTheDocument()
  act(() => window.dispatchEvent(new CustomEvent('cado-voice',{detail:{id:start.id,kind:'transcript',text:'Study now'}})))
  expect(transcript).toHaveBeenCalledWith('Study now')
  result.unmount()
  expect(calls).toContainEqual({action:'cancel',id:start.id})
  vi.stubGlobal('webkit', undefined)
})

it('shows native permission denial and does not pretend it is recording', async () => {
  const { act } = await import('@testing-library/react')
  const calls: Array<{action:string;id:string}> = []
  vi.stubGlobal('webkit', {messageHandlers:{cado:{postMessage:(message:string) => {
    if (message.startsWith('voice_engine:')) calls.push(JSON.parse(message.slice('voice_engine:'.length)))
  }}}})
  const user = userEvent.setup()
  const result = render(<VoiceControls response="" onTranscript={() => {}} busy={false}/>)
  await user.click(screen.getByRole('button', {name:'Start voice input'}))
  const start = calls.find(call => call.action === 'start')!
  act(() => window.dispatchEvent(new CustomEvent('cado-voice',{detail:{id:start.id,kind:'error',message:'Microphone permission was denied.'}})))
  expect(screen.getByRole('alert')).toHaveTextContent('Microphone permission was denied.')
  expect(screen.queryByText(/Listening/)).toBeNull()
  result.unmount()
  vi.stubGlobal('webkit', undefined)
})

it('sends a reviewed voice transcript to the existing request callback and speaks the real response', async () => {
  const { act, waitFor } = await import('@testing-library/react')
  const { default: Conversation } = await import('../components/VoiceConversation')
  const calls: Array<{action:string;id:string;text?:string}> = []
  vi.stubGlobal('webkit', {messageHandlers:{cado:{postMessage:(message:string) => {
    if (message.startsWith('voice_engine:')) calls.push(JSON.parse(message.slice('voice_engine:'.length)))
  }}}})
  const send = vi.fn(async () => 'Your actual reply.')
  const exit = vi.fn()
  const user = userEvent.setup()
  const result = render(<Conversation onSend={send} onExit={exit} onAbort={() => {}}/>)
  await user.click(screen.getByRole('button', {name:'Start listening'}))
  const start = calls.find(call => call.action === 'start')!
  act(() => window.dispatchEvent(new CustomEvent('cado-voice',{detail:{id:start.id,kind:'listening'}})))
  act(() => window.dispatchEvent(new CustomEvent('cado-voice',{detail:{id:start.id,kind:'finished',text:'Research AI internships'}})))
  expect(screen.getByRole('textbox',{name:'Voice transcript'})).toHaveValue('Research AI internships')
  expect(send).not.toHaveBeenCalled()
  await user.click(screen.getByRole('checkbox',{name:'Run a goal'}))
  await user.click(screen.getByRole('button',{name:'Send voice message'}))
  await waitFor(() => expect(send).toHaveBeenCalledWith('Research AI internships',true))
  expect(calls.some(call => call.action==='speak' && call.text==='Your actual reply.')).toBe(true)
  await user.click(screen.getByRole('button',{name:'Exit voice mode'}))
  expect(exit).toHaveBeenCalled()
  expect(calls.some(call => call.action==='stop')).toBe(true)
  result.unmount(); vi.stubGlobal('webkit',undefined)
})
