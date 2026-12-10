import { useState } from 'react'
import { Button } from '@/components/common/Button'
import apiClient from '@/lib/apiClient'
import { getLoginErrorMessage } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import type { LoginResult } from '@/hooks/useAuth'

interface Props {
  linkToken: string
  onSuccess: () => void
  onCancel: () => void
}

/** First SSO sign-in to an existing local account: its password, once. */
export function SSOLinkForm({ linkToken, onSuccess, onCancel }: Props) {
  const setAuth = useAuthStore((s) => s.setAuth)
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const res = await apiClient.post<{ data: LoginResult }>(
        '/auth/oidc/link', { password }, { headers: { Authorization: `Bearer ${linkToken}` } },
      )
      const { user, access_token } = res.data.data
      if (user && access_token) setAuth(user, access_token)
      onSuccess()
    } catch (err: unknown) {
      setError(getLoginErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div>
        <h2 style={{ fontSize: 16, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 4 }}>
          Link your IRDoc account
        </h2>
        <p style={{ fontSize: 13, color: 'var(--text-muted)' }}>
          You already have an IRDoc account with this email. Enter its password once to use SSO from now on. If
          you don't know it, ask an admin to switch your account to SSO.
        </p>
      </div>
      <div>
        <label htmlFor="link-password" className="field-label">IRDoc password</label>
        <input
          id="link-password"
          type="password"
          className="form-input"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          required
          autoFocus
        />
      </div>
      {error && (
        <p role="alert" style={{ fontSize: 13, color: 'var(--red)' }}>{error}</p>
      )}
      <Button type="submit" variant="accent" loading={loading} style={{ width: '100%', justifyContent: 'center' }}>
        Link and sign in
      </Button>
      <button
        type="button"
        className="btn btn-ghost"
        style={{ width: '100%', justifyContent: 'center' }}
        onClick={onCancel}
      >
        Cancel
      </button>
    </form>
  )
}
