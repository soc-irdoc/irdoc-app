import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { LoginPage } from '@/pages/LoginPage'
import apiClient from '@/lib/apiClient'
import { useAuthStore } from '@/stores/authStore'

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

  it('asks for the password of a local account and signs in with it', async () => {
    window.history.replaceState(null, '', '/login#sso_link=abc.def.ghi')
    const post = vi.mocked(apiClient.post)
    post.mockRejectedValueOnce({ isAxiosError: true, response: { status: 401, data: { detail: 'Wrong password' } } })
    post.mockResolvedValueOnce({ data: { data: { access_token: 'a.b.c', user: { id: '1', email: 'a@b.c' } } } })
    renderLogin()
    const field = await screen.findByLabelText('IRDoc password')
    expect(window.location.hash).toBe('')

    fireEvent.change(field, { target: { value: 'nope' } })
    fireEvent.click(screen.getByRole('button', { name: 'Link and sign in' }))
    expect(await screen.findByText('Wrong password')).toBeInTheDocument()

    fireEvent.change(field, { target: { value: 'right' } })
    fireEvent.click(screen.getByRole('button', { name: 'Link and sign in' }))
    await vi.waitFor(() => expect(useAuthStore.getState().accessToken).toBe('a.b.c'))
    expect(post).toHaveBeenLastCalledWith('/auth/oidc/link', { password: 'right' }, {
      headers: { Authorization: 'Bearer abc.def.ghi' },
    })
  })

  it('shows the normal form without a challenge', () => {
    window.history.replaceState(null, '', '/login')
    renderLogin()
    expect(screen.queryByText(/code for/)).not.toBeInTheDocument()
  })
})
