import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import type { OrgUser } from '@/types/admin'
import { LocalAdmins } from '../LocalAdmins'

const user = (name: string, change: Partial<OrgUser> = {}): OrgUser => ({
  id: name, email: `${name}@example.com`, full_name: name, role: 'admin', is_active: true, mfa_enabled: false,
  auth_provider: 'local', sso_linked: false, created_at: '2026-01-01T00:00:00Z', ...change,
})

const OTHERS = [
  user('entra', { auth_provider: 'oidc' }),
  user('ldap', { auth_provider: 'ldap' }),
  user('gone', { is_active: false }),
  user('analyst', { role: 'analyst' }),
]

describe('LocalAdmins', () => {
  it('lists only active admins with an IRDoc password', () => {
    render(<LocalAdmins users={[user('ada'), ...OTHERS]} loading={false} />)
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
    expect(screen.getByText('ada@example.com')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('warns when there are none, but not while loading', () => {
    const { rerender } = render(<LocalAdmins users={[]} loading />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    rerender(<LocalAdmins users={OTHERS} loading={false} />)
    expect(screen.getByRole('alert')).toHaveTextContent('No admin has a local account')
  })
})
