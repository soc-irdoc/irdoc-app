import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { LoginPage } from '@/pages/LoginPage'

vi.mock('@/lib/apiClient', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: { data: { setup_complete: true } } }), post: vi.fn() },
  mfaApi: { verify: vi.fn() },
}))
vi.mock('@/components/auth/MFAVerifyModal', () => ({
  MFAVerifyModal: ({ challengeToken }: { challengeToken: string }) => <div>code for {challengeToken}</div>,
}))

function renderLogin() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter><LoginPage /></MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('LoginPage after SSO', () => {
  afterEach(() => window.history.replaceState(null, '', '/'))

  it('asks for the TOTP code and removes the token from the address', async () => {
    window.history.replaceState(null, '', '/login#mfa_challenge=abc.def.ghi')
    renderLogin()
    expect(await screen.findByText('code for abc.def.ghi')).toBeInTheDocument()
    expect(window.location.hash).toBe('')
  })

  it('shows the normal form without a challenge', () => {
    window.history.replaceState(null, '', '/login')
    renderLogin()
    expect(screen.queryByText(/code for/)).not.toBeInTheDocument()
  })
})
