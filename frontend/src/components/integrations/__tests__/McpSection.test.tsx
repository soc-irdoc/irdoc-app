import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { McpSettings } from '@/hooks/useMcp'

const addToast = vi.fn()
vi.mock('@/stores/uiStore', () => ({
  useUIStore: (sel: (s: { addToast: typeof addToast }) => unknown) => sel({ addToast }),
}))

let settings: McpSettings
const save = vi.fn()
const create = vi.fn()
const end = vi.fn()
vi.mock('@/hooks/useMcp', () => ({
  useMcpSettings: () => ({ data: settings }),
  useSaveMcpSettings: () => ({ mutateAsync: save, isPending: false }),
  useCreateMcpClient: () => ({ mutateAsync: create, isPending: false }),
  useDeleteMcpClient: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useEndMcpConnection: () => ({ mutateAsync: end, isPending: false }),
}))

import { McpSection } from '../McpSection'

const toggle = () => document.querySelector('.toggle-switch input') as HTMLInputElement
const button = (name: string | RegExp) => screen.getByRole('button', { name })

describe('McpSection', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    settings = {
      enabled: false, vendors: [], unavailable_reason: null, server_url: 'https://irdoc.example.com/api/mcp',
      authorization_url: 'https://irdoc.example.com/api/mcp/oauth/authorize', token_url: 'https://irdoc.example.com/api/mcp/oauth/token',
      scopes: 'incidents.read', clients: [], connections: [], connection_days: 30, allow_write: true,
    }
  })

  it('needs an assistant before it can be enabled', async () => {
    render(<McpSection />)
    fireEvent.click(toggle())
    expect(button('Save')).toBeDisabled()
    expect(screen.queryByLabelText('Address for the assistant')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox', { name: /^Claude/ }))
    fireEvent.click(button('Save'))
    await waitFor(() => expect(save).toHaveBeenCalledWith({
      enabled: true, vendors: ['claude'], connection_days: 30, allow_write: true,
    }))
  })

  it('says why it is not available without HTTPS', () => {
    settings.unavailable_reason = 'IRDoc must be reachable over HTTPS.'
    render(<McpSection />)
    expect(screen.getByText('IRDoc must be reachable over HTTPS.')).toBeInTheDocument()
    fireEvent.click(toggle())
    expect(toggle().checked).toBe(false)
  })

  it('shows a new client secret once, and ends connections', async () => {
    Object.assign(settings, {
      enabled: true, vendors: ['copilot'],
      connections: [{
        id: 'c1', assistant: 'Claude', client_name: 'Claude', user_name: 'Ada', user_email: 'ada@example.com', can_write: true,
        created_at: '2026-12-01T00:00:00Z', last_used_at: '2026-12-01T00:00:00Z', expires_at: '2026-12-31T00:00:00Z',
      }],
    })
    create.mockResolvedValue({ client_id: 'id-1', client_secret: 's3cret' })
    render(<McpSection />)
    fireEvent.click(button(/Configure/))
    fireEvent.click(button('Create client'))
    expect(await screen.findByLabelText('Client secret')).toHaveValue('s3cret')
    expect(create.mock.calls[0][0].redirect_uri).toBe('https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect')
    fireEvent.click(button('Done'))
    expect(screen.queryByLabelText('Client secret')).not.toBeInTheDocument()

    fireEvent.click(button('Disconnect Claude for Ada'))
    await waitFor(() => expect(end).toHaveBeenCalledWith('c1'))
    fireEvent.click(toggle())
    expect(screen.getByRole('alert')).toHaveTextContent('Saving ends the connections')
  })

  it('sets how long a connection lasts and whether assistants may save', async () => {
    Object.assign(settings, { enabled: true, vendors: ['claude'] })
    render(<McpSection />)
    fireEvent.click(button(/Configure/))
    const days = screen.getByLabelText('Approve again after (days)') as HTMLInputElement
    expect(days.value).toBe('30')
    expect(button('Save')).toBeDisabled()
    fireEvent.change(days, { target: { value: '91' } })
    expect(button('Save')).toBeDisabled()
    fireEvent.change(days, { target: { value: '7' } })
    const write = screen.getByRole('checkbox', { name: /Assistants may save to IRDoc/ })
    expect(write).toBeChecked()
    fireEvent.click(write)
    fireEvent.click(button('Save'))
    await waitFor(() => expect(save).toHaveBeenCalledWith({
      enabled: true, vendors: ['claude'], connection_days: 7, allow_write: false,
    }))
  })
})
