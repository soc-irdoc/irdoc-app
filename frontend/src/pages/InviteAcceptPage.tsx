import { useState, useEffect } from 'react'
import { useParams, useNavigate, Link } from 'react-router-dom'
import { useAuthStore } from '@/stores/authStore'
import { Button } from '@/components/common/Button'
import apiClient from '@/lib/apiClient'
import { BrandLogo } from '@/components/common/BrandLogo'
import { FaLinkSlash } from 'react-icons/fa6'

interface InviteInfo {
  email: string
  org_name: string
  role: string
}

export default function InviteAcceptPage() {
  const { token } = useParams<{ token: string }>()
  const navigate = useNavigate()
  const { setAuth } = useAuthStore()

  const [inviteInfo, setInviteInfo] = useState<InviteInfo | null>(null)
  const [invalid, setInvalid] = useState(false)
  const [loading, setLoading] = useState(true)

  const [fullName, setFullName] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    if (!token) {
      setInvalid(true)
      setLoading(false)
      return
    }
    apiClient
      .get(`/users/invite/${token}`)
      .then((res) => {
        setInviteInfo(res.data.data)
      })
      .catch(() => {
        setInvalid(true)
      })
      .finally(() => {
        setLoading(false)
      })
  }, [token])

  async function handleAccept(e: React.FormEvent) {
    e.preventDefault()
    if (password.length < 8) {
      setError('Password must be at least 8 characters')
      return
    }
    setSubmitting(true)
    setError('')
    try {
      const res = await apiClient.post(`/users/invite/${token}/accept`, {
        full_name: fullName,
        password,
      })
      const { access_token, user } = res.data.data
      setAuth(user, access_token)
      navigate('/incidents', { replace: true })
    } catch (err: unknown) {
      const axiosErr = err as { response?: { data?: { detail?: string } } }
      setError(axiosErr.response?.data?.detail ?? 'Failed to accept invitation. Please try again.')
    } finally {
      setSubmitting(false)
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
      <main style={{ width: '100%', maxWidth: 380 }}>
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
          <p style={{ fontSize: 13, color: 'var(--text-muted)' }}>Team invitation</p>
        </div>

        <div
          style={{
            background: 'var(--bg-surface)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-panel)',
            padding: 32,
          }}
        >
          {loading ? (
            <div
              style={{
                textAlign: 'center',
                color: 'var(--text-muted)',
                fontSize: 14,
                padding: '16px 0',
              }}
            >
              Validating invitation…
            </div>
          ) : invalid ? (
            <div style={{ textAlign: 'center' }}>
              <div style={{ marginBottom: 12, color: 'var(--text-muted)' }}><FaLinkSlash size={24} aria-hidden="true" /></div>
              <h2
                style={{
                  fontSize: 16,
                  fontWeight: 600,
                  color: 'var(--text-primary)',
                  marginBottom: 8,
                }}
              >
                Invalid invitation
              </h2>
              <p style={{ fontSize: 13, color: 'var(--text-muted)', marginBottom: 20 }}>
                This invitation is invalid or has expired. Please ask your administrator for a new
                invite link.
              </p>
              <Link
                to="/login"
                style={{
                  fontSize: 13,
                  color: 'var(--text-primary)',
                  fontWeight: 500,
                }}
              >
                Back to sign in
              </Link>
            </div>
          ) : (
            <form onSubmit={handleAccept} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div>
                <h2
                  style={{
                    fontSize: 16,
                    fontWeight: 600,
                    color: 'var(--text-primary)',
                    marginBottom: 4,
                  }}
                >
                  You've been invited to join{' '}
                  <span>{inviteInfo?.org_name}</span>
                </h2>
                <p style={{ fontSize: 13, color: 'var(--text-muted)' }}>
                  Set up your account to join
                </p>
              </div>

              <div>
                <label htmlFor="invite-email" className="field-label">
                  Email
                </label>
                <input
                  id="invite-email"
                  type="email"
                  className="form-input"
                  value={inviteInfo?.email ?? ''}
                  readOnly
                  style={{ opacity: 0.7, cursor: 'not-allowed' }}
                />
              </div>

              <div>
                <label htmlFor="invite-name" className="field-label">
                  Full name
                </label>
                <input
                  id="invite-name"
                  type="text"
                  autoComplete="name"
                  className="form-input"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  required
                  autoFocus
                />
              </div>

              <div>
                <label htmlFor="invite-password" className="field-label">
                  Password
                </label>
                <input
                  id="invite-password"
                  type="password"
                  autoComplete="new-password"
                  className="form-input"
                  placeholder="At least 8 characters"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  minLength={8}
                  required
                />
              </div>

              {error && <p role="alert" style={{ fontSize: 13, color: 'var(--red)' }}>{error}</p>}

              <Button
                type="submit"
                variant="accent"
                loading={submitting}
                style={{ width: '100%', justifyContent: 'center', marginTop: 4 }}
              >
                Create account and join
              </Button>

              <div style={{ textAlign: 'center' }}>
                <Link
                  to="/login"
                  style={{
                    fontSize: 13,
                    color: 'var(--text-muted)',
                  }}
                >
                  Already have an account? Sign in
                </Link>
              </div>
            </form>
          )}
        </div>
      </main>
    </div>
  )
}
