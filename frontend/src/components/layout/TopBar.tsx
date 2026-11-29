import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { Disposition, Incident, IncidentSource, Severity, IncidentStatus } from '@/types/incident'
import {
  DISPOSITIONS, DISPOSITION_COLORS, DISPOSITION_LABELS, DISPOSITION_SHORT_LABELS,
  INCIDENT_SOURCES, INCIDENT_SOURCE_LABELS, INCIDENT_SOURCE_SHORT_LABELS,
  SEVERITIES, SEVERITY_COLORS, SEVERITY_LABELS, STATUS_COLORS,
} from '@/types/incident'
import { ExternalRefBadge } from '@/components/common/ExternalRefBadge'
import { copyToClipboard } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'
import { useAuthStore } from '@/stores/authStore'
import { useUpdateIncident, useDeleteIncident } from '@/hooks/useIncident'
import { useOrgUsers } from '@/hooks/useOrgUsers'
import { usePermission } from '@/lib/permissions'
import { lastListPath } from '@/lib/incidentListQuery'
import { Modal } from '@/components/common/Modal'
import { Button } from '@/components/common/Button'
import { EditableTitle } from './EditableTitle'
import { CloseIncidentModal, type CloseIncidentChoice } from './CloseIncidentModal'
import {
  FaArrowLeft, FaBoxArchive, FaChartColumn, FaCircleNodes, FaDesktop, FaFileLines, FaMagnifyingGlass, FaTimeline,
  FaTrashCan,
} from 'react-icons/fa6'

interface TopBarProps {
  incident: Incident
  activeSection: string
  onSectionChange: (section: string) => void
}

const SECTIONS = [
  { key: 'timeline', label: 'Timeline', icon: FaTimeline },
  { key: 'iocs',     label: 'IOCs',     icon: FaMagnifyingGlass },
  { key: 'assets',   label: 'Assets',   icon: FaDesktop },
  { key: 'evidence', label: 'Evidence', icon: FaBoxArchive },
  { key: 'summary',  label: 'Summary',  icon: FaChartColumn },
  { key: 'reports',  label: 'Reports',  icon: FaFileLines },
  { key: 'graph',    label: 'Graph',    icon: FaCircleNodes },
]

function PresenceAvatars({ incidentId }: { incidentId: string }) {
  const currentUser = useAuthStore((s) => s.user)
  const presence = useUIStore((s) => s.incidentPresence[incidentId] ?? [])
  const others = presence.filter((u) => u.id !== currentUser?.id)
  if (others.length === 0) return null

  const visible = others.slice(0, 4)
  const overflow = others.length - visible.length

  return (
    <div
      style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}
      title={others.map((u) => u.full_name).join(', ')}
    >
      {/* Live dot: someone else has this incident open right now */}
      <span aria-hidden="true" style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--green)', flexShrink: 0 }} />
      <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>Also viewing</span>
      <div style={{ display: 'flex', alignItems: 'center' }}>
        {visible.map((u, i) => (
          <div
            key={u.id}
            title={u.full_name}
            style={{ ...AVATAR_STYLE, marginLeft: i > 0 ? -4 : 0, boxShadow: '0 0 0 2px var(--bg-surface)', cursor: 'default' }}
          >
            {initialsOf(u)}
          </div>
        ))}
        {overflow > 0 && (
          <div style={{ ...AVATAR_STYLE, marginLeft: -4, boxShadow: '0 0 0 2px var(--bg-surface)', color: 'var(--text-muted)' }}>
            +{overflow}
          </div>
        )}
      </div>
    </div>
  )
}

/** Flat avatar used in the incident header (assignee, presence). */
const AVATAR_STYLE: React.CSSProperties = {
  width: 22, height: 22, borderRadius: '50%',
  background: 'var(--bg-elevated)',
  border: '1px solid var(--border)',
  color: 'var(--text-secondary)',
  fontSize: 11, fontWeight: 500,
  display: 'flex', alignItems: 'center', justifyContent: 'center',
  flexShrink: 0,
}

function initialsOf(u: { avatar_initials?: string | null; full_name: string }) {
  return u.avatar_initials || u.full_name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()
}

export function TopBar({ incident, activeSection, onSectionChange }: TopBarProps) {
  const navigate = useNavigate()
  const addToast = useUIStore((s) => s.addToast)
  const updateIncident = useUpdateIncident(incident.id)
  const { data: orgUsers = [] } = useOrgUsers()
  const [showDeleteModal, setShowDeleteModal] = useState(false)
  const [showCloseModal, setShowCloseModal] = useState(false)
  const deleteIncident = useDeleteIncident()
  const canDelete = usePermission('senior_analyst')
  const canEdit = usePermission('analyst')

  async function handleTitleSave(title: string) {
    try {
      await updateIncident.mutateAsync({ title })
      addToast('Incident renamed', 'success')
    } catch (err) {
      addToast('Failed to rename incident', 'error')
      throw err
    }
  }

  async function handleSeverityChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const severity = e.target.value as Severity
    try {
      await updateIncident.mutateAsync({ severity })
    } catch {
      addToast('Failed to update severity', 'error')
    }
  }

  async function handleStatusChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const status = e.target.value as IncidentStatus
    // Closing needs a final disposition (#124) and a source (#147): ask for
    // whichever is missing first (reopened incidents usually have both).
    if (status === 'closed' && (!incident.disposition || !incident.source)) {
      setShowCloseModal(true)
      return
    }
    try {
      await updateIncident.mutateAsync({ status })
    } catch {
      addToast('Failed to update status', 'error')
    }
  }

  async function handleCloseConfirm(choice: CloseIncidentChoice) {
    try {
      await updateIncident.mutateAsync({ status: 'closed', ...choice })
      setShowCloseModal(false)
      addToast('Incident closed', 'success')
    } catch {
      addToast('Failed to close incident', 'error')
    }
  }

  async function handleDispositionChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const disposition = e.target.value as Disposition
    try {
      await updateIncident.mutateAsync({ disposition })
    } catch {
      addToast('Failed to update disposition', 'error')
    }
  }

  async function handleSourceChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const source = e.target.value as IncidentSource
    try {
      await updateIncident.mutateAsync({ source })
    } catch {
      addToast('Failed to update source', 'error')
    }
  }

  async function handleAssigneeChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const assigned_to = e.target.value || null
    try {
      await updateIncident.mutateAsync({ assigned_to })
    } catch {
      addToast('Failed to update assignee', 'error')
    }
  }

  async function handleDeleteConfirm() {
    try {
      await deleteIncident.mutateAsync(incident.id)
      addToast('Incident deleted', 'success')
      navigate(lastListPath())
    } catch {
      addToast('Failed to delete incident', 'error')
    }
  }

  return (
    <div
      style={{
        background: 'var(--bg-surface)',
        borderBottom: '1px solid var(--border)',
        flexShrink: 0,
      }}
    >
      {/* Top row: incident header */}
      <div
        style={{
          height: 56,
          display: 'flex',
          alignItems: 'center',
          padding: '0 24px 0 16px',
          gap: 12,
        }}
      >
        {/* Back */}
        <button
          className="icon-btn"
          onClick={() => navigate(lastListPath())}
          aria-label="Back to incidents"
          title="Back to incidents"
          style={{ fontSize: 16 }}
        >
          <FaArrowLeft size={14} aria-hidden="true" />
        </button>

        {/* Severity badge */}
        <select
          className={`chip ${SEVERITY_COLORS[incident.severity]}`}
          value={incident.severity}
          onChange={handleSeverityChange}
          disabled={updateIncident.isPending}
          aria-label="Change severity"
          style={{
            fontFamily: 'var(--font-mono)',
            fontSize: 11,
            cursor: 'pointer',
            appearance: 'none',
            paddingRight: 6,
          }}
        >
          {SEVERITIES.map((sev) => (
            <option key={sev} value={sev}>{SEVERITY_LABELS[sev]}</option>
          ))}
        </select>

        {/* Incident ref */}
        <span
          style={{
            fontFamily: 'var(--font-mono)',
            fontSize: 12,
            color: 'var(--text-muted)',
          }}
        >
          {incident.incident_ref}
        </span>

        {/* Title */}
        <EditableTitle title={incident.title} canEdit={canEdit} onSave={handleTitleSave} />

        {/* External refs */}
        {incident.external_refs?.map((ref) => (
          <ExternalRefBadge key={ref.id} externalRef={ref} />
        ))}

        {/* Status */}
        <select
          className={`chip ${STATUS_COLORS[incident.status]}`}
          value={incident.status}
          onChange={handleStatusChange}
          disabled={updateIncident.isPending}
          aria-label="Change status"
          style={{ cursor: 'pointer', appearance: 'none', paddingRight: 6, flexShrink: 0 }}
        >
          <option value="open">OPEN</option>
          <option value="contained">CONTAINED</option>
          <option value="monitoring">MONITORING</option>
          <option value="closed">CLOSED</option>
        </select>

        {/* Final disposition (#124): once closed, or set before */}
        {(incident.disposition || incident.status === 'closed') && (
          <select
            className={`chip ${incident.disposition ? DISPOSITION_COLORS[incident.disposition] : 'chip-muted'}`}
            value={incident.disposition ?? ''}
            onChange={handleDispositionChange}
            disabled={updateIncident.isPending}
            aria-label="Change disposition"
            title={incident.disposition ? DISPOSITION_LABELS[incident.disposition] : 'No disposition set'}
            style={{ cursor: 'pointer', appearance: 'none', paddingRight: 6, flexShrink: 0, maxWidth: 180 }}
          >
            {!incident.disposition && <option value="" disabled>NO DISPOSITION</option>}
            {DISPOSITIONS.map((d) => (
              <option key={d} value={d}>{DISPOSITION_SHORT_LABELS[d]}</option>
            ))}
          </select>
        )}

        {/* What triggered the investigation (#147). Editable in any status,
            so incidents closed before it existed can be backfilled. */}
        <select
          className={`chip ${incident.source ? 'chip-blue' : 'chip-yellow'}`}
          value={incident.source ?? ''}
          onChange={handleSourceChange}
          disabled={updateIncident.isPending}
          aria-label="Change source"
          title={incident.source ? `Source: ${INCIDENT_SOURCE_LABELS[incident.source]}` : 'Source not recorded'}
          style={{ cursor: 'pointer', appearance: 'none', paddingRight: 6, flexShrink: 0, maxWidth: 160 }}
        >
          {!incident.source && <option value="" disabled>NO SOURCE</option>}
          {INCIDENT_SOURCES.map((s) => (
            <option key={s} value={s}>{INCIDENT_SOURCE_SHORT_LABELS[s]}</option>
          ))}
        </select>

        {/* Assignee */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
          {incident.assigned_user && (
            <div style={AVATAR_STYLE}>{initialsOf(incident.assigned_user)}</div>
          )}
          <select
            className="chip chip-muted"
            value={incident.assigned_to ?? ''}
            onChange={handleAssigneeChange}
            disabled={updateIncident.isPending}
            aria-label="Change assignee"
            style={{ cursor: 'pointer', appearance: 'none', paddingRight: 6, maxWidth: 130 }}
          >
            <option value="">Unassigned</option>
            {orgUsers.map((u) => (
              <option key={u.id} value={u.id}>{u.full_name}</option>
            ))}
          </select>
        </div>

        {/* Presence */}
        <PresenceAvatars incidentId={incident.id} />

        {/* Actions */}
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => {
              copyToClipboard(incident.incident_ref)
              addToast('Copied to clipboard', 'success')
            }}
          >
            Copy ID
          </button>
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => onSectionChange('reports')}
          >
            Report
          </button>
          {canDelete && (
            <button
              className="btn btn-ghost btn-sm"
              onClick={() => setShowDeleteModal(true)}
              title="Delete incident"
              aria-label="Delete incident"
              style={{ padding: '4px 8px' }}
            >
              <FaTrashCan size={14} aria-hidden="true" />
            </button>
          )}
        </div>
      </div>

      {/* Section tabs */}
      <div
        style={{
          display: 'flex',
          gap: 4,
          padding: '0 16px',
          overflowX: 'auto',
        }}
      >
        {SECTIONS.map((sec) => {
          const active = activeSection === sec.key
          return (
            <button
              key={sec.key}
              onClick={() => onSectionChange(sec.key)}
              aria-current={active ? 'page' : undefined}
              style={{
                padding: '12px',
                fontSize: 13,
                fontWeight: 500,
                color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                background: 'transparent',
                border: 'none',
                borderBottom: `2px solid ${active ? 'var(--accent)' : 'transparent'}`,
                cursor: 'pointer',
                whiteSpace: 'nowrap',
                transition: 'color var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease)',
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                fontFamily: 'var(--font-sans)',
              }}
            >
              <sec.icon
                size={14}
                aria-hidden="true"
                style={{ flexShrink: 0, color: active ? 'var(--accent)' : 'var(--text-muted)' }}
              />
              {sec.label}
            </button>
          )
        })}
      </div>

      <CloseIncidentModal
        open={showCloseModal}
        incidentRef={incident.incident_ref}
        needDisposition={!incident.disposition}
        needSource={!incident.source}
        loading={updateIncident.isPending}
        onConfirm={handleCloseConfirm}
        onClose={() => setShowCloseModal(false)}
      />

      <Modal open={showDeleteModal} title="Delete incident" onClose={() => setShowDeleteModal(false)}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <p style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
            Delete{' '}
            <strong style={{ color: 'var(--text-primary)' }}>
              {incident.incident_ref}
            </strong>
            ? This will permanently remove all timeline entries, IOCs, tasks, and
            attachments. This cannot be undone.
          </p>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setShowDeleteModal(false)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              onClick={handleDeleteConfirm}
              loading={deleteIncident.isPending}
              disabled={deleteIncident.isPending}
            >
              Delete
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
