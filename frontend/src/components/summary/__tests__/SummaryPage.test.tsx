import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { SummaryPage } from '../SummaryPage'

const incident = {
  id: 'i1', incident_ref: 'INC-2026-0002', title: 'T', severity: 'critical', status: 'monitoring',
  executive_summary: '', notes: '', lessons_learned: '', actions_todo: '',
  ai_summary: null, ai_recommendations: null, attack_vector: [], affected_users: 0,
  opened_at: '2026-09-26T10:00:00Z', created_at: '2026-09-26T10:00:00Z', updated_at: '2026-09-26T10:00:00Z',
  text_versions: { executive_summary: 'e', notes: 'e', lessons_learned: 'e', actions_todo: 'e' },
}
const aiState = { enabled: false, disabled: true }

const timelineEntries = vi.hoisted(() => [] as Array<{ time_spent_minutes?: number | null }>)
vi.mock('@/hooks/useIncident', () => ({
  useIncident: () => ({ data: incident, isLoading: false }),
  useUpdateIncident: () => ({ mutateAsync: vi.fn(), mutate: vi.fn() }),
}))
vi.mock('@/hooks/useAiConfig', async (orig) => ({
  ...(await orig<typeof import('@/hooks/useAiConfig')>()),
  useAiStatus: () => aiState,
}))
vi.mock('@/components/common/RichTextEditor', () => ({ RichTextEditor: () => <div /> }))
vi.mock('@/hooks/useTimeline', () => ({ useTimeline: () => ({ data: timelineEntries }) }))
vi.mock('@/lib/websocket', () => ({ getSocket: () => ({ on: vi.fn(), off: vi.fn() }) }))

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <SummaryPage incidentId="i1" />
    </QueryClientProvider>,
  )
}

describe('SummaryPage', () => {
  beforeEach(() => Object.assign(aiState, { enabled: false, disabled: true }))

  it('colours severity and status cards by value on a single line (#66)', () => {
    renderPage()
    const sev = within(screen.getByTestId('stat-severity')).getByText('CRITICAL')
    const status = within(screen.getByTestId('stat-status')).getByText('MONITORING')
    expect(sev.style.color).toBe('var(--crimson)')
    expect(sev.style.fontSize).toBe('18px')
    expect(sev.style.whiteSpace).toBe('nowrap')
    expect(status.style.color).toBe('var(--blue)')
    expect(screen.getByTestId('stat-severity').style.borderTop).toContain('var(--crimson)')
  })

  it('shows the final disposition as the outcome (#124)', () => {
    Object.assign(incident, { disposition: null })
    const { unmount } = renderPage()
    expect(within(screen.getByTestId('stat-outcome')).getByText('Not set')).toBeInTheDocument()
    unmount()

    Object.assign(incident, { disposition: 'tp_accepted_risk' })
    renderPage()
    const outcome = within(screen.getByTestId('stat-outcome')).getByText('True Positive - Accepted Risk')
    expect(outcome.style.color).toBe('var(--yellow)')
    Object.assign(incident, { disposition: null })
  })

  it('greys out AI cards and their Generate buttons when AI is disabled (#68)', () => {
    renderPage()
    for (const label of ['AI Summary', 'AI Recommendations']) {
      const card = screen.getByTestId(`ai-section-${label}`)
      expect(card).toHaveAttribute('aria-disabled', 'true')
      expect(within(card).getByRole('button', { name: 'Generate' })).toBeDisabled()
      expect(within(card).getByText(/AI is disabled/)).toBeInTheDocument()
    }
  })

  it('enables AI cards when AI is on', () => {
    Object.assign(aiState, { enabled: true, disabled: false })
    renderPage()
    const card = screen.getByTestId('ai-section-AI Summary')
    expect(within(card).getByRole('button', { name: 'Generate' })).toBeEnabled()
  })
})
