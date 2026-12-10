import type { OrgUser } from '@/types/admin'

/** The admins who can still sign in when Entra ID or the LDAP directory is down. */
export function LocalAdmins({ users, loading }: { users: OrgUser[]; loading: boolean }) {
  const admins = users.filter((u) => u.is_active && u.role === 'admin' && u.auth_provider === 'local')
  if (loading) return <p style={{ fontSize: 12, color: 'var(--text-muted)' }}>Loading…</p>

  if (admins.length === 0) {
    return (
      <p role="alert" style={{ fontSize: 13, color: 'var(--text-secondary)', border: '1px solid var(--yellow)', borderRadius: 10, padding: '12px 16px' }}>
        <strong>No admin has a local account.</strong> If Entra ID or the LDAP directory is down, nobody can manage
        IRDoc. Invite an admin who signs in with an IRDoc password.
      </p>
    )
  }

  return (
    <>
      <p style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 12 }}>
        These admins sign in with an IRDoc password, so they can still get in when Entra ID or the LDAP directory is
        down. Keep at least one.
      </p>
      <ul style={{ listStyle: 'none', margin: 0, padding: 0, background: 'var(--bg-elevated)', border: '1px solid var(--border)', borderRadius: 10 }}>
        {admins.map((u) => (
          <li key={u.id} style={{ padding: '10px 16px', display: 'flex', alignItems: 'center', gap: 12 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>{u.full_name}</div>
              <div style={{ fontSize: 12, color: 'var(--text-muted)', overflowWrap: 'anywhere' }}>{u.email}</div>
            </div>
            <span className={`chip ${u.mfa_enabled ? 'chip-green' : 'chip-yellow'}`}>{u.mfa_enabled ? 'MFA on' : 'No MFA'}</span>
          </li>
        ))}
      </ul>
    </>
  )
}
