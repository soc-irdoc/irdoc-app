import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { OrgHealthTile } from '@/pages/OverviewPage'
import type { DashboardStats } from '@/types/dashboard'

function renderTile(health: Partial<NonNullable<DashboardStats['org_health']>>) {
  const data = {
    org_health: {
      active_users: 0,
      mfa_enabled_count: 0,
      mfa_eligible_users: 0,
      sso_users: 0,
      pending_invites: 0,
      total_integrations: 0,
      active_integrations: 0,
      ...health,
    },
  } as DashboardStats
  render(<OrgHealthTile data={data} />)
}

describe('OrgHealthTile', () => {
  it('leaves SSO users out of the MFA total and lists them separately', () => {
    renderTile({ active_users: 6, mfa_enabled_count: 1, mfa_eligible_users: 1, sso_users: 5 })
    expect(screen.getByText('1 / 1')).toBeInTheDocument()
    expect(screen.getByText('MFA via SSO')).toBeInTheDocument()
    expect(screen.getByText('5')).toBeInTheDocument()
  })

  it('shows no MFA total when everyone signs in with SSO', () => {
    renderTile({ active_users: 5, sso_users: 5 })
    expect(screen.queryByText('MFA enabled')).not.toBeInTheDocument()
    expect(screen.getByText('MFA via SSO')).toBeInTheDocument()
  })

  it('shows no SSO line without SSO users', () => {
    renderTile({ active_users: 2, mfa_enabled_count: 1, mfa_eligible_users: 2 })
    expect(screen.getByText('1 / 2')).toBeInTheDocument()
    expect(screen.queryByText('MFA via SSO')).not.toBeInTheDocument()
  })
})
