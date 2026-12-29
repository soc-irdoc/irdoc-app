import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { BrandLogo } from '@/components/common/BrandLogo'
import { Button } from '@/components/common/Button'
import { useApprovalDetails, useDecideApproval } from '@/hooks/useMcp'
import { clearPendingApproval, getPendingApproval, storePendingApproval } from '@/lib/pendingApproval'
import { getErrorMessage } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'

/** The request in the address, taken out of it, or the one from before signing in. */
function takeRequest(): string | null {
  const request = new URLSearchParams(window.location.hash.slice(1)).get('request')
  if (request) {
    storePendingApproval(request)
    window.history.replaceState(window.history.state, '', window.location.pathname)
    return request
  }
  return getPendingApproval()
}

const textStyle: React.CSSProperties = { fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.6 }

/** Where a user lets an AI assistant use IRDoc in their name (#209). */
export function ConnectAssistantPage({ isRestoring }: { isRestoring: boolean }) {
  const navigate = useNavigate()
  const user = useAuthStore((s) => s.user)
  const [request] = useState(takeRequest)
  const { data: details, error } = useApprovalDetails(user ? request : null)
  const decide = useDecideApproval()
  const [allowWrite, setAllowWrite] = useState(true)
  const [problem, setProblem] = useState('')
  const [done, setDone] = useState(false)

  // Sign in first; App brings the user back here
  useEffect(() => {
    if (!isRestoring && !user && request) navigate('/login', { replace: true })
  }, [isRestoring, user, request, navigate])

  // Signed in and shown: from here on the request lives in this page only, so
  // leaving it doesn't bring the user back later
  useEffect(() => {
    if (details || error) clearPendingApproval()
  }, [details, error])

  async function handleDecision(approve: boolean) {
    if (!request || !details) return
    setProblem('')
    try {
      const { redirect_to } = await decide.mutateAsync({ request, approve, allow_write: allowWrite && details.can_write })
      if (!/^https?:\/\//.test(redirect_to)) throw new Error('Unexpected address')
      setDone(true)
      window.location.assign(redirect_to)
    } catch (err) {
      setProblem(getErrorMessage(err, 'Something went wrong. Start the connection again in your assistant.'))
    }
  }

  const isLocal = details?.vendor === 'local'
  const name = isLocal ? `an app on this computer that calls itself "${details?.client_name}"` : details?.assistant

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg-base)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
      <main style={{ width: '100%', maxWidth: 460 }}>
        <div style={{ textAlign: 'center', marginBottom: 24 }}>
          <BrandLogo size={48} style={{ display: 'block', margin: '0 auto' }} />
        </div>
        <div style={{ background: 'var(--bg-surface)', border: '1px solid var(--border)', borderRadius: 'var(--radius-panel)', padding: 32, display: 'flex', flexDirection: 'column', gap: 16 }}>
          {!request || error ? (
            <>
              <h1 style={{ fontSize: 18, fontWeight: 600, color: 'var(--text-primary)' }}>Nothing to approve</h1>
              <p role="alert" style={textStyle}>
                {error
                  ? getErrorMessage(error, 'This request is no longer valid.')
                  : 'Start the connection in your AI assistant. It brings you here to approve it.'}
              </p>
              <Button variant="ghost" onClick={() => navigate('/overview', { replace: true })} style={{ justifyContent: 'center' }}>
                Go to IRDoc
              </Button>
            </>
          ) : done ? (
            <p role="status" style={textStyle}>Going back to {isLocal ? 'the app' : details?.assistant}… You can close this page if nothing happens.</p>
          ) : !details ? (
            <p style={textStyle}>Loading…</p>
          ) : (
            <>
              <h1 style={{ fontSize: 18, fontWeight: 600, color: 'var(--text-primary)', overflowWrap: 'anywhere' }}>
                Let {name} use IRDoc?
              </h1>
              <p style={textStyle}>
                It will act as <strong style={{ color: 'var(--text-primary)' }}>{user?.full_name}</strong> ({user?.email}),
                with your role, for {details.days} {details.days === 1 ? 'day' : 'days'}. You can end this at any time in Settings.
              </p>
              <div style={{ ...textStyle, background: 'var(--bg-elevated)', border: '1px solid var(--border)', borderRadius: 10, padding: '12px 16px' }}>
                <p>It can read every incident you can see, with its timeline, IOCs, tasks and assets.</p>
                {details.can_write && (
                  <label style={{ display: 'flex', gap: 8, alignItems: 'flex-start', marginTop: 10, cursor: 'pointer' }}>
                    <input type="checkbox" checked={allowWrite} onChange={(e) => setAllowWrite(e.target.checked)} style={{ marginTop: 4 }} />
                    <span>It can also save AI summaries, AI recommendations and AI-assisted reports</span>
                  </label>
                )}
                <p style={{ marginTop: 10 }}>It can&apos;t delete or close anything, change what analysts wrote, or open evidence files.</p>
              </div>
              <p style={{ ...textStyle, fontSize: 12 }}>
                {isLocal
                  ? 'Incident data goes to this app, which can pass it on to its AI provider.'
                  : <>Incident data goes to <strong style={{ color: 'var(--text-primary)' }}>{details.host}</strong>.</>}{' '}
                Only allow this if you started it yourself just now. If a link brought you here, choose Cancel.
              </p>
              {problem && <p role="alert" style={{ fontSize: 13, color: 'var(--red)' }}>{problem}</p>}
              <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                <Button variant="ghost" onClick={() => handleDecision(false)} disabled={decide.isPending}>Cancel</Button>
                <Button variant="accent" onClick={() => handleDecision(true)} loading={decide.isPending}>Allow</Button>
              </div>
            </>
          )}
        </div>
      </main>
    </div>
  )
}
