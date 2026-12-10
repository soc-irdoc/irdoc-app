import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuthStore } from '@/stores/authStore'
import { useDashboardStats } from '@/hooks/useDashboardStats'
import { getTimeRange, TIME_RANGE_LABELS, type TimeRangeOption } from '@/utils/timeRange'
import { ProgressBar } from '@/components/common/ProgressBar'
import { EmptyState } from '@/components/common/EmptyState'
import { AppShell } from '@/components/layout/AppShell'
import { SEVERITY_COLORS, SEVERITY_LABELS, type Severity } from '@/types/incident'
import type { DashboardStats } from '@/types/dashboard'
import { FaChartColumn } from 'react-icons/fa6'

// ── Colours ───────────────────────────────────────────────────────────────────
// Same meaning as the status and severity chips everywhere else in the app,
// as theme variables so both themes get their own shade.
const STATUS_ORDER = ['open', 'contained', 'monitoring', 'closed']
const STATUS_COLOR: Record<string, string> = {
  open: 'var(--red)',
  contained: 'var(--yellow)',
  monitoring: 'var(--blue)',
  closed: 'var(--green)',
}
const STATUS_NAME: Record<string, string> = {
  open: 'Open', contained: 'Contained', monitoring: 'Monitoring', closed: 'Closed',
}
const SEV_ORDER = ['critical', 'high', 'medium', 'low']
const SEV_COLOR: Record<string, string> = {
  critical: 'var(--crimson)',
  high: 'var(--red)',
  medium: 'var(--yellow)',
  low: 'var(--blue)',
}
const SEV_NAME: Record<string, string> = {
  critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low',
}
const PRIORITY_COLOR: Record<string, string> = {
  critical: 'var(--red)', high: 'var(--yellow)', medium: 'var(--blue)', low: 'var(--green)',
}
const NEUTRAL_BAR = 'var(--text-muted)'

const MONO: React.CSSProperties = { fontFamily: 'var(--font-mono)', fontVariantNumeric: 'tabular-nums' }

// ── Shared primitives ─────────────────────────────────────────────────────────
function Tile({ title, meta, children, style = {} }: {
  title: string
  meta?: React.ReactNode
  children: React.ReactNode
  style?: React.CSSProperties
}) {
  return (
    <section style={{
      background: 'var(--bg-card)',
      border: '1px solid var(--border)',
      borderRadius: 'var(--radius-card)',
      padding: 20,
      display: 'flex',
      flexDirection: 'column',
      gap: 12,
      minWidth: 0,
      ...style,
    }}>
      <header style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 12 }}>
        <h2 style={{ fontSize: 14, fontWeight: 500, color: 'var(--text-primary)' }}>{title}</h2>
        {meta && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{meta}</span>}
      </header>
      {children}
    </section>
  )
}

function Empty({ children }: { children: React.ReactNode }) {
  return <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>{children}</div>
}

function ItemRow({ children, onClick }: { children: React.ReactNode; onClick?: () => void }) {
  const base: React.CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    gap: 12,
    minHeight: 36,
    padding: '0 8px',
    margin: '0 -8px',
    borderRadius: 'var(--radius-sm)',
    width: 'calc(100% + 16px)',
    textAlign: 'left',
    background: 'none',
    border: 'none',
  }
  if (onClick) {
    return (
      <button onClick={onClick} className="overview-row" style={{ ...base, cursor: 'pointer' }}>
        {children}
      </button>
    )
  }
  return <div style={base}>{children}</div>
}

function SevChip({ severity }: { severity: string }) {
  const cls = SEVERITY_COLORS[severity as Severity] ?? 'chip-muted'
  return (
    <span className={`chip ${cls}`} style={{ minWidth: 76, justifyContent: 'center', flexShrink: 0 }}>
      {SEVERITY_LABELS[severity as Severity] ?? severity.toUpperCase()}
    </span>
  )
}

function RowTitle({ title }: { title: string }) {
  return (
    <span style={{ flex: 1, minWidth: 0, fontSize: 13, color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
      {title}
    </span>
  )
}

function Ago({ iso }: { iso: string }) {
  const mins = Math.floor((Date.now() - new Date(iso).getTime()) / 60000)
  const label = mins < 1 ? 'now'
    : mins < 60 ? `${mins}m ago`
    : mins < 1440 ? `${Math.floor(mins / 60)}h ago`
    : `${Math.floor(mins / 1440)}d ago`
  return (
    <time dateTime={iso} title={new Date(iso).toISOString().replace('T', ' ').slice(0, 16) + 'Z'}
      style={{ ...MONO, fontSize: 12, color: 'var(--text-muted)', flexShrink: 0 }}>
      {label}
    </time>
  )
}

function StatRow({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 13, minHeight: 28 }}>
      <span style={{ color: 'var(--text-secondary)' }}>{label}</span>
      <span style={{ ...MONO, fontWeight: 500, color: color ?? 'var(--text-primary)' }}>{value}</span>
    </div>
  )
}

/** Name, a thin bar and a count, for ranked lists. The leader gets the accent. */
function RankRow({ label, count, max, lead, capitalize = false }: {
  label: string; count: number; max: number; lead: boolean; capitalize?: boolean
}) {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 160px) 1fr 32px', alignItems: 'center', gap: 12, minHeight: 28 }}>
      <span title={label} style={{
        fontSize: 13, color: 'var(--text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        textTransform: capitalize ? 'capitalize' : undefined,
      }}>
        {label}
      </span>
      <ProgressBar value={Math.round((count / max) * 100)} color={lead ? 'var(--accent)' : NEUTRAL_BAR} />
      <span style={{ ...MONO, fontSize: 12, color: 'var(--text-secondary)', textAlign: 'right' }}>{count}</span>
    </div>
  )
}

/** One stacked bar for a share, with a counted legend under it. */
function Breakdown({ label, counts, order, colors, names }: {
  label: string
  counts: Record<string, number>
  order: string[]
  colors: Record<string, string>
  names: Record<string, string>
}) {
  const keys = [...order.filter((k) => k in counts), ...Object.keys(counts).filter((k) => !order.includes(k))]
  const total = keys.reduce((s, k) => s + (counts[k] ?? 0), 0)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>{label}</div>
      <div role="img" aria-label={`${label}: ${keys.map((k) => `${names[k] ?? k} ${counts[k]}`).join(', ')}`}
        style={{ display: 'flex', gap: 2, height: 8, borderRadius: 4, overflow: 'hidden', background: 'var(--bg-elevated)' }}>
        {total > 0 && keys.filter((k) => counts[k] > 0).map((k) => (
          <div key={k} style={{ flex: counts[k], background: colors[k] ?? NEUTRAL_BAR }} />
        ))}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', columnGap: 16 }}>
        {keys.map((k) => (
          <div key={k} style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 24, fontSize: 13 }}>
            <span aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 2, background: colors[k] ?? NEUTRAL_BAR, flexShrink: 0 }} />
            <span style={{ flex: 1, color: 'var(--text-secondary)' }}>{names[k] ?? k}</span>
            <span style={{ ...MONO, fontSize: 12, color: 'var(--text-primary)' }}>{counts[k]}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

function SkeletonTile({ height }: { height: number }) {
  return <div aria-hidden="true" style={{ height, background: 'var(--bg-card)', border: '1px solid var(--border)', borderRadius: 'var(--radius-card)' }} />
}

// ── Tiles ─────────────────────────────────────────────────────────────────────
function CasesTile({ data, rangeLabel }: { data: DashboardStats; rangeLabel: string }) {
  return (
    <Tile title="Cases" meta={rangeLabel}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
        <span style={{ ...MONO, fontSize: 28, fontWeight: 500, color: 'var(--text-primary)', lineHeight: 1.1 }}>
          {data.incidents.total}
        </span>
        <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>
          {data.incidents.total === 1 ? 'incident' : 'incidents'}
        </span>
      </div>
      <Breakdown label="Status" counts={data.incidents.by_status} order={STATUS_ORDER} colors={STATUS_COLOR} names={STATUS_NAME} />
      <Breakdown label="Severity" counts={data.incidents.by_severity} order={SEV_ORDER} colors={SEV_COLOR} names={SEV_NAME} />
    </Tile>
  )
}

function RecentCasesTile({ data }: { data: DashboardStats }) {
  const navigate = useNavigate()
  const incidents = data.incidents.recent

  return (
    <Tile title="Recent cases">
      {incidents.length === 0
        ? <Empty>No recent cases</Empty>
        : <div>
            {incidents.map((inc) => (
              <ItemRow key={inc.id} onClick={() => navigate(`/incidents/${inc.id}`)}>
                <SevChip severity={inc.severity} />
                <RowTitle title={inc.title} />
                <Ago iso={inc.created_at} />
              </ItemRow>
            ))}
          </div>
      }
    </Tile>
  )
}

function TeamWorkloadTile({ data }: { data: DashboardStats }) {
  const workload = data.team_workload
  const maxCount = Math.max(...workload.map((w) => w.open_count), 1)

  return (
    <Tile title="Team workload" meta="Open cases">
      {workload.length === 0
        ? <Empty>No active assignments</Empty>
        : <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {workload.map((member) => (
              <RankRow
                key={member.user_id}
                label={member.full_name}
                count={member.open_count}
                max={maxCount}
                lead={member.open_count === maxCount}
              />
            ))}
          </div>
      }
    </Tile>
  )
}

function MyTasksTile({ data }: { data: DashboardStats }) {
  const navigate = useNavigate()
  const stats = data.my_stats

  return (
    <Tile title="My tasks">
      {!stats || stats.recent_tasks.length === 0
        ? <Empty>No pending tasks</Empty>
        : <>
            <div>
              {stats.recent_tasks.map((task) => (
                <ItemRow key={task.id} onClick={() => navigate(`/incidents/${task.incident_id}/tasks`)}>
                  <span aria-label={`${task.priority} priority`} style={{ width: 8, height: 8, borderRadius: '50%', background: PRIORITY_COLOR[task.priority] ?? NEUTRAL_BAR, flexShrink: 0 }} />
                  <RowTitle title={task.title} />
                  <span style={{ ...MONO, fontSize: 12, color: 'var(--text-muted)', flexShrink: 0 }}>{task.incident_ref}</span>
                </ItemRow>
              ))}
            </div>
            <div style={{ marginTop: 'auto', paddingTop: 8, display: 'flex', gap: 12, alignItems: 'baseline' }}>
              <span style={{ ...MONO, fontSize: 28, fontWeight: 500, color: 'var(--accent)', lineHeight: 1.1 }}>{stats.pending_tasks}</span>
              <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>
                pending across {stats.assigned_count} case{stats.assigned_count !== 1 ? 's' : ''}
              </span>
            </div>
          </>
      }
    </Tile>
  )
}

function MyCasesTile({ data }: { data: DashboardStats }) {
  const navigate = useNavigate()
  const led = data.led_cases
  const unassigned = led?.unassigned_count ?? 0

  return (
    <Tile title="Cases I lead">
      {led?.recent.length
        ? <div>
            {led.recent.map((inc) => (
              <ItemRow key={inc.id} onClick={() => navigate(`/incidents/${inc.id}`)}>
                <SevChip severity={inc.severity} />
                <RowTitle title={inc.title} />
              </ItemRow>
            ))}
          </div>
        : <Empty>No cases led in this period</Empty>
      }
      <div style={{ marginTop: 'auto', paddingTop: 8, display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12 }}>
        {[
          { value: led?.count ?? 0, label: 'Led', color: 'var(--text-primary)' },
          { value: data.resolved_count, label: 'Resolved', color: 'var(--text-primary)' },
          { value: unassigned, label: 'Unassigned', color: unassigned ? 'var(--red)' : 'var(--text-primary)' },
        ].map(({ value, label, color }) => (
          <div key={label}>
            <div style={{ ...MONO, fontSize: 20, fontWeight: 500, color, lineHeight: 1.2 }}>{value}</div>
            <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>{label}</div>
          </div>
        ))}
      </div>
    </Tile>
  )
}

function AttackVectorsTile({ data }: { data: DashboardStats }) {
  const vectors = data.attack_vectors ?? []
  const maxCount = Math.max(...vectors.map((v) => v.count), 1)

  return (
    <Tile title="Top attack vectors">
      {vectors.length === 0
        ? <Empty>No data in this period</Empty>
        : <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {vectors.map((v, i) => (
              <RankRow key={v.vector} label={v.vector} count={v.count} max={maxCount} lead={i === 0} capitalize />
            ))}
          </div>
      }
    </Tile>
  )
}

export function OrgHealthTile({ data }: { data: DashboardStats }) {
  const health = data.org_health
  if (!health) return null
  // SSO users are not in this total: their identity provider handles MFA
  const eligible = health.mfa_eligible_users
  const mfaPct = eligible > 0 ? Math.round((health.mfa_enabled_count / eligible) * 100) : 0
  const mfaColor = mfaPct < 80 ? 'var(--yellow)' : 'var(--green)'

  return (
    <Tile title="Org health">
      <div>
        <StatRow label="Active users" value={String(health.active_users)} />
        {eligible > 0 && (
          <>
            <StatRow label="MFA enabled" value={`${health.mfa_enabled_count} / ${eligible}`} color={mfaColor} />
            <div style={{ margin: '4px 0 8px' }}>
              <ProgressBar value={mfaPct} color={mfaColor} />
            </div>
          </>
        )}
        {health.sso_users > 0 && <StatRow label="MFA via SSO" value={String(health.sso_users)} />}
        <StatRow label="Pending invites" value={String(health.pending_invites)} />
        <StatRow label="Integrations" value={`${health.active_integrations} / ${health.total_integrations}`} />
      </div>
    </Tile>
  )
}

function UserActivityTile({ data }: { data: DashboardStats }) {
  const audit = data.recent_audit ?? []

  return (
    <Tile title="Recent activity">
      {audit.length === 0
        ? <Empty>No recent activity</Empty>
        : <div>
            {audit.map((entry, i) => (
              <ItemRow key={i}>
                <span style={{ ...MONO, fontSize: 12, color: 'var(--text-muted)', width: 56, flexShrink: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {entry.action.split('.').pop()}
                </span>
                <span style={{ flex: 1, minWidth: 0, fontSize: 13, color: 'var(--text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {entry.user_email}
                </span>
                <Ago iso={entry.created_at} />
              </ItemRow>
            ))}
          </div>
      }
    </Tile>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────
export function OverviewPage() {
  const user = useAuthStore((s) => s.user)
  const [range, setRange] = useState<TimeRangeOption>('30d')
  const { from_dt, to_dt } = useMemo(() => getTimeRange(range), [range])
  const { data, isLoading, isError } = useDashboardStats(from_dt, to_dt)
  const isAdmin = user?.role === 'admin'
  const secondRow = isAdmin ? 'repeat(3, minmax(0, 1fr))' : 'minmax(0, 2fr) minmax(0, 1fr)'

  return (
    <AppShell>
      <div style={{ padding: '24px 32px 32px', display: 'flex', flexDirection: 'column', gap: 16, flex: 1, overflowY: 'auto' }}>
        {/* Header */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', minHeight: 32 }}>
          <h1 style={{ fontSize: 20, fontWeight: 600, color: 'var(--text-primary)', fontFamily: 'var(--font-sans)' }}>
            Overview
          </h1>
          <select
            value={range}
            onChange={(e) => setRange(e.target.value as TimeRangeOption)}
            aria-label="Time range"
            style={{
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-control)',
              height: 32,
              padding: '0 12px',
              fontSize: 13,
              fontFamily: 'var(--font-sans)',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            {(Object.keys(TIME_RANGE_LABELS) as TimeRangeOption[]).map((opt) => (
              <option key={opt} value={opt}>{TIME_RANGE_LABELS[opt]}</option>
            ))}
          </select>
        </div>

        {isError && (
          <div role="alert" style={{ padding: '12px 16px', background: 'var(--red-dim)', border: '1px solid var(--red)', borderRadius: 'var(--radius-control)', fontSize: 13, color: 'var(--red)' }}>
            Failed to load dashboard stats. Please refresh.
          </div>
        )}

        {isLoading && (
          <>
            <div style={{ display: 'grid', gridTemplateColumns: 'minmax(280px, 1fr) minmax(0, 2fr)', gap: 16 }}>
              <SkeletonTile height={320} /><SkeletonTile height={320} />
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: secondRow, gap: 16 }}>
              <SkeletonTile height={240} /><SkeletonTile height={240} />{isAdmin && <SkeletonTile height={240} />}
            </div>
          </>
        )}

        {!isLoading && data && (
          data.incidents.total === 0 && range !== 'all'
            ? <EmptyState
                icon={FaChartColumn}
                title="No incidents in this period"
                description="Try expanding the time range or check back later."
                action={
                  <button className="btn btn-accent" onClick={() => setRange('all')}>
                    View all time
                  </button>
                }
              />
            : <>
                {/* Row 1: case breakdown | recent cases */}
                <div style={{ display: 'grid', gridTemplateColumns: 'minmax(280px, 1fr) minmax(0, 2fr)', gap: 16, alignItems: 'stretch' }}>
                  <CasesTile data={data} rangeLabel={TIME_RANGE_LABELS[range]} />
                  <RecentCasesTile data={data} />
                </div>

                {/* Row 2: team workload + role-specific */}
                <div style={{ display: 'grid', gridTemplateColumns: secondRow, gap: 16, alignItems: 'stretch' }}>
                  <TeamWorkloadTile data={data} />
                  {isAdmin ? (
                    <>
                      <OrgHealthTile data={data} />
                      <UserActivityTile data={data} />
                    </>
                  ) : user?.role === 'senior_analyst' ? (
                    <MyCasesTile data={data} />
                  ) : user?.role === 'viewer' ? (
                    <AttackVectorsTile data={data} />
                  ) : (
                    <MyTasksTile data={data} />
                  )}
                </div>
              </>
        )}
      </div>
    </AppShell>
  )
}
