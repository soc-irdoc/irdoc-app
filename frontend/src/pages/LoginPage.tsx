import { useState, useEffect } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useLogin } from '@/hooks/useAuth'
import { useAuthStore } from '@/stores/authStore'
import { Button } from '@/components/common/Button'
import apiClient from '@/lib/apiClient'
import { APPROVAL_PATH, getPendingApproval } from '@/lib/pendingApproval'
import { getLoginErrorMessage } from '@/lib/utils'
import { MFAVerifyModal } from '@/components/auth/MFAVerifyModal'
import { MFASetupWizard } from '@/components/auth/MFASetupWizard'
import { SSOLinkForm } from '@/components/auth/SSOLinkForm'
import { BrandLogo } from '@/components/common/BrandLogo'
import { FaUserShield } from 'react-icons/fa6'

/** Where to go after signing in: on with approving an AI assistant (#209), or to the incidents. */
const destination = () => (getPendingApproval() ? APPROVAL_PATH : '/incidents')

export function LoginPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const login = useLogin()
  const goOn = () => navigate(destination(), { replace: true })
  const user = useAuthStore((s) => s.user)

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const reason = searchParams.get('reason')
  const [error, setError] = useState(
    reason === 'idle'
      ? 'You were signed out after a period of inactivity. Please log in again.'
      : reason === 'session_expired'
        ? 'Your session expired. Please log in again.'
        : searchParams.get('sso_error') === 'identity_mismatch'
          ? 'The IRDoc account with your email is linked to a different sign-in. Ask an admin to check it in Org Settings.'
          : '',
  )
  const [mfaChallengeToken, setMfaChallengeToken] = useState<string | null>(null)
  const [mfaSetupToken, setMfaSetupToken] = useState<string | null>(null)
  const [ssoLinkToken, setSsoLinkToken] = useState<string | null>(null)

  // Check if first-run setup is needed
  const [needsSetup, setNeedsSetup] = useState(false)
  const [ldapEnabled, setLdapEnabled] = useState(false)
  const [setupName, setSetupName] = useState('')
  const [setupEmail, setSetupEmail] = useState('admin@localhost')
  const [setupPw, setSetupPw] = useState('')
  const [setupLoading, setSetupLoading] = useState(false)

  // First SSO sign-in of a user who already has a local account: the backend
  // sends them here to enter their TOTP code, or without TOTP their password,
  // once. Take the token out of the address bar.
  useEffect(() => {
    const params = new URLSearchParams(window.location.hash.slice(1))
    const challenge = params.get('mfa_challenge')
    const link = params.get('sso_link')
    if (!challenge && !link) return
    window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
    setMfaChallengeToken(challenge)
    setSsoLinkToken(link)
  }, [])

  useEffect(() => {
    if (user) navigate(destination(), { replace: true })
  }, [user, navigate])

  useEffect(() => {
    apiClient.get<{ data: { setup_complete: boolean; ldap_enabled?: boolean } }>('/auth/setup-status')
      .then((res) => {
        if (!res.data.data.setup_complete) setNeedsSetup(true)
        setLdapEnabled(res.data.data.ldap_enabled ?? false)
      })
      .catch(() => {})
  }, [])

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    try {
      const result = await login.mutateAsync({ email, password })
      if (result.mfa_challenge_token) {
        setMfaChallengeToken(result.mfa_challenge_token)
        return
      }
      if (result.mfa_setup_token) {
        setMfaSetupToken(result.mfa_setup_token)
        return
      }
      goOn()
    } catch (err: unknown) {
      setError(getLoginErrorMessage(err))
    }
  }

  // Full-page takeover - wizard replaces the login page entirely
  if (mfaSetupToken) {
    return (
      <MFASetupWizard
        setupToken={mfaSetupToken}
        onSuccess={goOn}
      />
    )
  }

  async function handleSetup(e: React.FormEvent) {
    e.preventDefault()
    setSetupLoading(true)
    try {
      await apiClient.post('/auth/setup', {
        full_name: setupName,
        email: setupEmail,
        password: setupPw,
      })
      setNeedsSetup(false)
      setEmail(setupEmail)
      setPassword(setupPw)
    } catch {
      setError('Setup failed. Please try again.')
    } finally {
      setSetupLoading(false)
    }
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        background: 'var(--bg-base)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 24,
      }}
    >
      <main className="animate-enter-up" style={{ width: '100%', maxWidth: 380 }}>
        {/* Logo */}
        <div style={{ textAlign: 'center', marginBottom: 32 }}>
          <BrandLogo size={56} style={{ display: 'block', margin: '0 auto 12px' }} />
          <h1
            style={{
              fontFamily: 'var(--font-sans)',
              fontSize: 28,
              fontWeight: 600,
              color: 'var(--text-primary)',
              letterSpacing: '-0.01em',
              marginBottom: 4,
            }}
          >
            IRDoc
          </h1>
          <p style={{ fontSize: 13, color: 'var(--text-muted)' }}>
            Incident response, documented
          </p>
        </div>

        <div
          style={{
            background: 'var(--bg-surface)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-panel)',
            padding: 32,
          }}
        >
          {needsSetup ? (
            /* First-run setup */
            <form onSubmit={handleSetup} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div>
                <h2 style={{ fontSize: 16, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 4 }}>
                  Initial setup
                </h2>
                <p style={{ fontSize: 13, color: 'var(--text-muted)' }}>Create the admin account for this workspace</p>
              </div>
              <div>
                <label htmlFor="setup-name" className="field-label">Full name</label>
                <input
                  id="setup-name"
                  type="text"
                  className="form-input"
                  value={setupName}
                  onChange={(e) => setSetupName(e.target.value)}
                  autoComplete="name"
                  required
                  autoFocus
                />
              </div>
              <div>
                <label htmlFor="setup-email" className="field-label">Admin email</label>
                <input
                  id="setup-email"
                  type="email"
                  className="form-input"
                  value={setupEmail}
                  onChange={(e) => setSetupEmail(e.target.value)}
                  autoComplete="email"
                  required
                />
              </div>
              <div>
                <label htmlFor="setup-password" className="field-label">Password</label>
                <input
                  id="setup-password"
                  type="password"
                  className="form-input"
                  placeholder="At least 12 characters"
                  value={setupPw}
                  onChange={(e) => setSetupPw(e.target.value)}
                  autoComplete="new-password"
                  minLength={12}
                  required
                />
              </div>
              {error && (
                <p role="alert" style={{ fontSize: 13, color: 'var(--red)' }}>{error}</p>
              )}
              <Button type="submit" variant="accent" loading={setupLoading} style={{ width: '100%', justifyContent: 'center' }}>
                Create account
              </Button>
            </form>
          ) : ssoLinkToken ? (
            <SSOLinkForm
              linkToken={ssoLinkToken}
              onSuccess={goOn}
              onCancel={() => setSsoLinkToken(null)}
            />
          ) : (
            /* Login form */
            <form onSubmit={handleLogin} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <h2 style={{ fontSize: 16, fontWeight: 600, color: 'var(--text-primary)' }}>
                Sign in to your workspace
              </h2>
              <div>
                <label htmlFor="login-email" className="field-label">
                  {ldapEnabled ? 'Email or username' : 'Email'}
                </label>
                <input
                  id="login-email"
                  type={ldapEnabled ? 'text' : 'email'}
                  className="form-input"
                  placeholder={ldapEnabled ? undefined : 'you@example.com'}
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  autoComplete="username"
                  required
                  autoFocus
                />
              </div>
              <div>
                <label htmlFor="login-password" className="field-label">Password</label>
                <input
                  id="login-password"
                  type="password"
                  className="form-input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  required
                />
              </div>
              {error && (
                <p role="alert" style={{ fontSize: 13, color: 'var(--red)' }}>{error}</p>
              )}
              <Button
                type="submit"
                variant="accent"
                loading={login.isPending}
                style={{ width: '100%', justifyContent: 'center', marginTop: 4 }}
              >
                Sign in
              </Button>

              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 12,
                }}
              >
                <div style={{ flex: 1, height: 1, background: 'var(--border)' }} />
                <span style={{ fontSize: 12, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
                  or
                </span>
                <div style={{ flex: 1, height: 1, background: 'var(--border)' }} />
              </div>

              <button
                type="button"
                className="btn btn-ghost"
                style={{ width: '100%', justifyContent: 'center' }}
                onClick={async () => {
                  try {
                    const res = await apiClient.get<{ data: { redirect_url: string } }>('/auth/oidc/login')
                    window.location.href = res.data.data.redirect_url
                  } catch {
                    setError('SSO is not configured for this organisation.')
                  }
                }}
              >
                <FaUserShield size={14} aria-hidden="true" /> Sign in with SSO
              </button>
            </form>
          )}
        </div>
      </main>

      {mfaChallengeToken && (
        <MFAVerifyModal
          challengeToken={mfaChallengeToken}
          onSuccess={goOn}
        />
      )}
    </div>
  )
}
