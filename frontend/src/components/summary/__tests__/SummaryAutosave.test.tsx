// The Summary text cards with the real editor and a fake server (#223)
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { Editor } from '@tiptap/core'

type Field = 'executive_summary' | 'notes' | 'lessons_learned' | 'actions_todo'

const server = vi.hoisted(() => ({
  text: {} as Record<string, string>,
  version: {} as Record<string, number>,
  puts: [] as Array<Record<string, unknown>>,
  /** Holds GET answers back until released, like a slow network */
  holdGets: false,
  held: [] as Array<() => void>,
}))

function incident() {
  const fields: Field[] = ['executive_summary', 'notes', 'lessons_learned', 'actions_todo']
  return {
    id: 'i1', incident_ref: 'INC-1', title: 'T', severity: 'low', status: 'open', ai_summary: null, ai_recommendations: null,
    attack_vector: [], affected_users: 0, opened_at: '2026-12-01T00:00:00Z', created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...Object.fromEntries(fields.map((f) => [f, server.text[f] ?? ''])),
    text_versions: Object.fromEntries(fields.map((f) => [f, `v${server.version[f] ?? 0}`])),
  }
}

/** Someone else saves */
function otherUserSaves(field: Field, text: string) {
  server.text[field] = text
  server.version[field] = (server.version[field] ?? 0) + 1
}

vi.mock('@/lib/apiClient', () => ({
  default: {
    get: vi.fn(() => {
      const snapshot = { data: { data: incident() } } // what the server has now
      if (!server.holdGets) return Promise.resolve(snapshot)
      return new Promise((resolve) => server.held.push(() => resolve(snapshot)))
    }),
    put: vi.fn(async (_url: string, body: Record<string, unknown>) => {
      server.puts.push(body)
      const bases = (body.base_versions ?? {}) as Record<string, string>
      for (const [field, base] of Object.entries(bases)) {
        if (base !== `v${server.version[field] ?? 0}`) {
          const error = Object.assign(new Error('409'), {
            isAxiosError: true,
            response: { status: 409, data: { detail: {
              code: 'text_conflict', field, current: server.text[field] ?? '', version: `v${server.version[field] ?? 0}`,
            } } },
          })
          throw error
        }
      }
      for (const [field, value] of Object.entries(body)) {
        if (field !== 'base_versions') otherUserSaves(field as Field, value as string)
      }
      return { data: { data: incident() } }
    }),
  },
}))
vi.mock('@/hooks/useAiConfig', async (orig) => ({
  ...(await orig<typeof import('@/hooks/useAiConfig')>()),
  useAiStatus: () => ({ enabled: false, disabled: true }),
}))
vi.mock('@/hooks/useTimeline', () => ({ useTimeline: () => ({ data: [] }) }))
vi.mock('@/lib/websocket', () => ({ getSocket: () => ({ on: vi.fn(), off: vi.fn() }) }))

import { SummaryPage } from '../SummaryPage'
import { useAuthStore } from '@/stores/authStore'

// Layout calls the editor makes, which jsdom doesn't have
Element.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getClientRects = () => [] as unknown as DOMRectList
Range.prototype.getBoundingClientRect = () => ({ top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }) as DOMRect

const CARDS: Field[] = ['executive_summary', 'notes', 'lessons_learned', 'actions_todo']
const editor = (field: Field) =>
  (document.querySelectorAll('.ProseMirror')[CARDS.indexOf(field)] as unknown as { editor: Editor }).editor
const typeAtCursor = (field: Field, text: string) => act(async () => { editor(field).commands.insertContent(text) })
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

let client: QueryClient
async function renderPage() {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(<QueryClientProvider client={client}><SummaryPage incidentId="i1" /></QueryClientProvider>)
  await wait(50)
  return view
}

describe('Summary text cards', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    Object.assign(server, { text: {}, version: {}, puts: [], holdGets: false, held: [] })
    sessionStorage.clear()
    useAuthStore.setState({ user: { id: 'u1' } as never })
  })
  afterEach(() => vi.useRealTimers())

  it('a task item: the cursor stays where the user types after a save', async () => {
    await renderPage()
    await act(async () => { editor('actions_todo').chain().toggleTaskList().insertContent('Block IP').run() })
    await wait(1100)
    expect(server.text.actions_todo).toContain('Block IP')
    await typeAtCursor('actions_todo', ' at the firewall')
    expect(editor('actions_todo').getText().trim()).toBe('Block IP at the firewall')
    await wait(1100)
    expect(server.text.actions_todo).toContain('Block IP at the firewall')
  })

  it('a pasted link: kept, and the cursor stays put after a save', async () => {
    await renderPage()
    await act(async () => {
      editor('executive_summary').commands.insertContent('<p>See <a href="https://example.com">the IOC</a> here</p>')
      editor('executive_summary').commands.setTextSelection(5)
    })
    await wait(1100)
    expect(editor('executive_summary').state.selection.from).toBe(5)
    expect(editor('executive_summary').getHTML()).toContain('href="https://example.com"')
  })

  it('typing during a save goes in the next save, without any warning', async () => {
    server.holdGets = false
    await renderPage()
    await typeAtCursor('notes', 'First')
    await wait(1000) // save starts
    await typeAtCursor('notes', ' second')
    await wait(1100)
    expect(server.text.notes).toBe('<p>First second</p>')
    expect(editor('notes').getText()).toBe('First second')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText(/Someone else/)).not.toBeInTheDocument()
  })

  it('a reload that started before a save does not bring back older text', async () => {
    await renderPage()
    server.holdGets = true
    await act(async () => { void client.invalidateQueries({ queryKey: ['incident', 'i1'] }) }) // e.g. back to the tab
    await typeAtCursor('notes', 'Pasted details')
    await wait(1100)
    await act(async () => { server.held.forEach((release) => release()) })
    await wait(50)
    expect(editor('notes').getText()).toBe('Pasted details')
    expect(server.text.notes).toBe('<p>Pasted details</p>')
  })

  it('saves at once when the user leaves the card', async () => {
    await renderPage()
    await typeAtCursor('lessons_learned', 'Quick')
    await act(async () => { editor('lessons_learned').view.dom.dispatchEvent(new FocusEvent('blur')) })
    await wait(10)
    expect(server.text.lessons_learned).toBe('<p>Quick</p>')
  })

  it('shows what someone else saved while nobody edits the card', async () => {
    await renderPage()
    otherUserSaves('notes', '<p>From a colleague</p>')
    await act(async () => { await client.refetchQueries({ queryKey: ['incident', 'i1'] }) })
    await wait(10)
    expect(editor('notes').getText()).toBe('From a colleague')
  })

  it('never overwrites a colleague silently: the user chooses', async () => {
    await renderPage()
    await typeAtCursor('notes', 'Mine')
    otherUserSaves('notes', '<p>Theirs</p>')
    await act(async () => { await client.refetchQueries({ queryKey: ['incident', 'i1'] }) })
    await wait(10)
    expect(screen.getByRole('status')).toHaveTextContent('Someone else saved this text while you were editing')
    expect(editor('notes').getText()).toBe('Mine') // still what the user typed

    await wait(1100)
    expect(server.text.notes).toBe('<p>Theirs</p>') // refused
    expect(screen.getByRole('alert')).toHaveTextContent('your changes were not saved')
    fireEvent.click(screen.getByRole('button', { name: 'Keep my text' }))
    await wait(10)
    expect(server.text.notes).toBe('<p>Mine</p>')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('or loads the other version instead', async () => {
    await renderPage()
    await typeAtCursor('notes', 'Mine')
    otherUserSaves('notes', '<p>Theirs</p>')
    await wait(1100)
    fireEvent.click(screen.getByRole('button', { name: 'Load their version' }))
    expect(editor('notes').getText()).toBe('Theirs')
    await wait(1100)
    expect(server.text.notes).toBe('<p>Theirs</p>')
  })

  it('brings back unsaved text after a reload of the page', async () => {
    const first = await renderPage()
    server.holdGets = true // the save never answers: the tab is reloaded first
    await typeAtCursor('executive_summary', 'Not saved yet')
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
    first.unmount()

    server.holdGets = false
    server.puts = []
    vi.mocked((await import('@/lib/apiClient')).default.put).mockClear()
    await renderPage()
    expect(editor('executive_summary').getText()).toBe('Not saved yet')
    await wait(50)
    expect(server.text.executive_summary).toBe('<p>Not saved yet</p>')
  })
})
