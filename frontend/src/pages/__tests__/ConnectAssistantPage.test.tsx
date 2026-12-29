import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/lib/apiClient', () => ({ default: { post } }))

import { ConnectAssistantPage } from '@/pages/ConnectAssistantPage'
import { getPendingApproval } from '@/lib/pendingApproval'
import { useAuthStore } from '@/stores/authStore'
import type { User } from '@/types/user'

const DETAILS = { vendor: 'claude', assistant: 'Claude', client_name: 'Claude', host: 'claude.ai', can_write: true, days: 30 }
const assign = vi.fn()

function renderPage(details: object | Error = DETAILS) {
  post.mockImplementation(async (url: string) => {
    if (url !== '/mcp/authorize/details') return { data: { data: { redirect_to: 'https://claude.ai/api/mcp/auth_callback?code=c' } } }
    if (details instanceof Error) throw details
    return { data: { data: details } }
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/connect-assistant']}>
        <Routes>
          <Route path="/connect-assistant" element={<ConnectAssistantPage isRestoring={false} />} />
          <Route path="/login" element={<p>login page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ConnectAssistantPage', () => {
  const original = window.location

  beforeEach(() => {
    sessionStorage.clear()
    vi.clearAllMocks()
    useAuthStore.setState({ user: { full_name: 'Ada', email: 'ada@example.com' } as User, accessToken: 't' })
    window.history.replaceState(null, '', '/connect-assistant#request=abc.def')
    Object.defineProperty(window, 'location', {
      configurable: true, value: { hash: original.hash, pathname: original.pathname, assign },
    })
  })
  afterEach(() => Object.defineProperty(window, 'location', { configurable: true, value: original }))

  it('approves, without saving rights if the user unchecks them', async () => {
    renderPage()
    expect(await screen.findByRole('heading')).toHaveTextContent('Let Claude use IRDoc?')
    expect(screen.getByText('claude.ai')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://claude.ai/api/mcp/auth_callback?code=c'))
    expect(post).toHaveBeenLastCalledWith('/mcp/authorize', { request: 'abc.def', approve: true, allow_write: false })
    expect(getPendingApproval()).toBeNull()
  })

  it('tells the assistant when the user cancels', async () => {
    renderPage({ ...DETAILS, can_write: false })
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    await waitFor(() => expect(post).toHaveBeenLastCalledWith('/mcp/authorize', { request: 'abc.def', approve: false, allow_write: false }))
  })

  it('says how long the connection lasts', async () => {
    renderPage({ ...DETAILS, days: 1 })
    expect(await screen.findByText(/for 1 day\./)).toBeInTheDocument()
  })

  it('keeps the request while the user signs in', async () => {
    useAuthStore.setState({ user: null, accessToken: null })
    renderPage()
    expect(await screen.findByText('login page')).toBeInTheDocument()
    expect(getPendingApproval()).toBe('abc.def')
    expect(post).not.toHaveBeenCalled()
  })

  it('does not present a local app by the name it chose', async () => {
    renderPage({ ...DETAILS, vendor: 'local', assistant: 'Apps on the user\'s computer', client_name: 'Claude', host: 'localhost' })
    expect(await screen.findByRole('heading')).toHaveTextContent('an app on this computer that calls itself "Claude"')
  })

  it('forgets a request that is no longer valid', async () => {
    renderPage(new Error('gone'))
    expect(await screen.findByRole('alert')).toHaveTextContent('no longer valid')
    expect(screen.queryByRole('button', { name: 'Allow' })).not.toBeInTheDocument()
    expect(getPendingApproval()).toBeNull()
  })
})
