import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useIncidents, useCreateIncident, useIncidentTemplates, useUpdateIncident, useDeleteIncident, useBulkSetSource } from '@/hooks/useIncident'
import { AppShell } from '@/components/layout/AppShell'
import { Modal } from '@/components/common/Modal'
import { Button } from '@/components/common/Button'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { EmptyState } from '@/components/common/EmptyState'
import { ExternalRefBadge } from '@/components/common/ExternalRefBadge'
import { Pagination } from '@/components/common/Pagination'
import { SourceSelect } from '@/components/incident/SourceSelect'
import { useUIStore } from '@/stores/uiStore'
import { useAuthStore } from '@/stores/authStore'
import { usePermission } from '@/lib/permissions'
import {
  DISPOSITION_COLORS,
  DISPOSITION_LABELS,
  DISPOSITION_SHORT_LABELS,
  INCIDENT_SOURCES,
  INCIDENT_SOURCE_LABELS,
  INCIDENT_SOURCE_SHORT_LABELS,
  SOURCE_NOT_RECORDED,
  SEVERITIES,
  SEVERITY_LABELS,
  SEVERITY_COLORS,
  STATUS_LABELS,
  STATUS_COLORS,
  type IncidentSource,
  type Severity,
  type IncidentStatus,
  type Incident,
} from '@/types/incident'
import {
  FIRST_CLICK_ORDER,
  PAGE_SIZES,
  parseListQuery,
  rememberListQuery,
  toApiParams,
  toSearchParams,
  type IncidentListQuery,
  type IncidentSortKey,
  type SortOrder,
  type SourceFilter,
} from '@/lib/incidentListQuery'
import { formatDateTime, formatRelative, getErrorMessage } from '@/lib/utils'
import { FaArrowDown, FaArrowUp, FaBolt, FaHandPointUp, FaPlus, FaTrashCan } from 'react-icons/fa6'

function AssigneeDisplay({ incident, onPickUp }: { incident: Incident; onPickUp: (e: React.MouseEvent) => void }) {
  const { assigned_user } = incident
  if (assigned_user) {
    const initials = assigned_user.avatar_initials
      || assigned_user.full_name.split(' ').map(p => p[0]).join('').slice(0, 2).toUpperCase()
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }} title={assigned_user.full_name}>
        <div style={{
          width: 22, height: 22, borderRadius: '50%',
          background: 'var(--bg-elevated)', border: '1px solid var(--border)', color: 'var(--text-secondary)',
          fontSize: 11, fontWeight: 500,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          flexShrink: 0,
        }}>
          {initials}
        </div>
        <span className="incident-owner-name incident-truncate" style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
          {assigned_user.full_name}
        </span>
      </div>
    )
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
      <span className="incident-owner-name" style={{ fontSize: 13, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
        Unassigned
      </span>
      <button
        className="btn btn-ghost btn-sm"
        onClick={onPickUp}
        title="Pick up"
        style={{ fontSize: 12, padding: '2px 8px', flexShrink: 0 }}
      >
        <FaHandPointUp size={12} aria-hidden="true" />
        <span className="incident-pickup-label">Pick up</span>
      </button>
    </div>
  )
}

// One row of the incidents list. Shares the .incident-grid template with the
// header, so every column lines up across rows (#126).
function IncidentRow({
  incident,
  onOpen,
  canDelete,
  onDeleteRequest,
  selectable,
  selected,
  onToggle,
}: {
  incident: Incident
  onOpen: () => void
  canDelete: boolean
  onDeleteRequest: (incident: Incident) => void
  selectable: boolean
  selected: boolean
  onToggle: (incident: Incident) => void
}) {
  const addToast = useUIStore((s) => s.addToast)
  const currentUser = useAuthStore((s) => s.user)
  const updateIncident = useUpdateIncident(incident.id)

  async function handlePickUp(e: React.MouseEvent) {
    e.stopPropagation()
    if (!currentUser) return
    try {
      await updateIncident.mutateAsync({ assigned_to: currentUser.id })
    } catch {
      addToast('Failed to pick up incident', 'error')
    }
  }

  return (
    <div
      className="incident-row incident-grid"
      data-selected={selected}
      role="link"
      tabIndex={0}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && e.target === e.currentTarget) onOpen()
      }}
    >
      {/* Severity, with the bulk-selection checkbox (#153) */}
      <div className="incident-cell-sev" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        {selectable && (
          <input
            type="checkbox"
            checked={selected}
            onChange={() => onToggle(incident)}
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.stopPropagation()}
            aria-label={`Select ${incident.incident_ref}`}
            style={{ accentColor: 'var(--accent)', cursor: 'pointer', flexShrink: 0 }}
          />
        )}
        <span className={`chip chip-fixed ${SEVERITY_COLORS[incident.severity]}`}>
          {SEVERITY_LABELS[incident.severity]}
        </span>
      </div>

      {/* Ref */}
      <span
        className="incident-cell-ref incident-truncate"
        style={{ fontFamily: 'var(--font-mono)', fontVariantNumeric: 'tabular-nums', fontSize: 12, color: 'var(--text-muted)' }}
      >
        {incident.incident_ref}
      </span>

      {/* Title + created */}
      <div className="incident-cell-title" style={{ minWidth: 0 }}>
        <p
          className="incident-truncate"
          title={incident.title}
          style={{ fontSize: 14, fontWeight: 500, color: 'var(--text-primary)', marginBottom: 4 }}
        >
          {incident.title}
        </p>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0, overflow: 'hidden' }}>
          {incident.external_refs?.map((ref) => (
            <ExternalRefBadge key={ref.id} externalRef={ref} />
          ))}
          <span
            style={{ fontSize: 12, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}
            title={formatDateTime(incident.created_at)}
          >
            {formatRelative(incident.created_at)}
          </span>
        </div>
      </div>

      {/* Source: what triggered the investigation (#147, #171) */}
      <div className="incident-cell-source" style={{ minWidth: 0 }}>
        {incident.source ? (
          <span
            className="chip chip-fixed incident-truncate"
            title={INCIDENT_SOURCE_LABELS[incident.source]}
            style={{ maxWidth: '100%', color: 'var(--text-secondary)', borderColor: 'var(--border)' }}
          >
            {INCIDENT_SOURCE_SHORT_LABELS[incident.source]}
          </span>
        ) : (
          <span
            className="chip chip-fixed chip-yellow"
            title="What triggered this investigation was not recorded. Set it from the incident header."
          >
            NO SOURCE
          </span>
        )}
      </div>

      {/* Owner */}
      <div className="incident-cell-owner" style={{ minWidth: 0 }}>
        <AssigneeDisplay incident={incident} onPickUp={handlePickUp} />
      </div>

      {/* Status, with the final disposition below it (#124) */}
      <div className="incident-cell-status incident-cell-center">
        <span className={`chip chip-fixed ${STATUS_COLORS[incident.status]}`}>
          {STATUS_LABELS[incident.status]}
        </span>
        {incident.disposition && (
          <span
            className={`chip ${DISPOSITION_COLORS[incident.disposition]}`}
            title={DISPOSITION_LABELS[incident.disposition]}
            style={{ fontSize: 11, maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}
          >
            {DISPOSITION_SHORT_LABELS[incident.disposition]}
          </span>
        )}
      </div>

      {/* Actions */}
      <div className="incident-cell-actions" style={{ display: 'flex', justifyContent: 'flex-end' }}>
        {canDelete && (
          <button
            className="btn btn-ghost btn-sm"
            onClick={(e) => { e.stopPropagation(); onDeleteRequest(incident) }}
            title="Delete incident"
            aria-label={`Delete ${incident.incident_ref}`}
            style={{ padding: '4px 8px', border: 'none', color: 'var(--text-muted)' }}
          >
            <FaTrashCan size={14} aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  )
}

const SORT_COLUMNS: Array<{ key: IncidentSortKey; label: string }> = [
  { key: 'severity', label: 'Severity' },
  { key: 'ref', label: 'ID' },
  { key: 'title', label: 'Title' },
  { key: 'source', label: 'Source' },
  { key: 'owner', label: 'Owner' },
  { key: 'status', label: 'Status' },
]

function SortButton({
  column,
  label,
  query,
  onSort,
}: {
  column: IncidentSortKey
  label: string
  query: IncidentListQuery
  onSort: (column: IncidentSortKey) => void
}) {
  const active = query.sort === column
  const Arrow = query.order === 'asc' ? FaArrowUp : FaArrowDown
  return (
    <button
      type="button"
      className="incident-sort-btn"
      data-active={active}
      onClick={() => onSort(column)}
      title={`Sort by ${label.toLowerCase()}`}
      aria-label={
        active
          ? `${label}, sorted ${query.order === 'asc' ? 'ascending' : 'descending'}. Click to reverse.`
          : `Sort by ${label.toLowerCase()}`
      }
    >
      {label}
      {active && <Arrow size={10} aria-hidden="true" />}
    </button>
  )
}

// Column headers; click to sort, click again to reverse (#128).
function IncidentListHeader({
  query,
  onSort,
  selection,
}: {
  query: IncidentListQuery
  onSort: (column: IncidentSortKey) => void
  selection?: { all: boolean; some: boolean; onToggleAll: () => void }
}) {
  return (
    <div className="incident-list-header incident-grid">
      {SORT_COLUMNS.map(({ key, label }) => (
        <div
          key={key}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            minWidth: 0,
            justifyContent: key === 'status' ? 'center' : undefined,
          }}
        >
          {key === 'severity' && selection && (
            <input
              type="checkbox"
              checked={selection.all}
              ref={(el) => { if (el) el.indeterminate = selection.some && !selection.all }}
              onChange={selection.onToggleAll}
              aria-label="Select all incidents on this page"
              style={{ accentColor: 'var(--accent)', cursor: 'pointer', margin: 0 }}
            />
          )}
          <SortButton column={key} label={label} query={query} onSort={onSort} />
          {/* The created time sits under the title, so it sorts from here */}
          {key === 'title' && (
            <>
              <span aria-hidden="true">/</span>
              <SortButton column="created" label="Created" query={query} onSort={onSort} />
            </>
          )}
        </div>
      ))}
      <div />
    </div>
  )
}

const SEVERITY_NAMES: Record<Severity, string> = {
  critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low',
}

const STATUS_TABS: Array<{ value: IncidentStatus | 'all'; label: string }> = [
  { value: 'all',        label: 'All' },
  { value: 'open',       label: 'Open' },
  { value: 'contained',  label: 'Contained' },
  { value: 'monitoring', label: 'Monitoring' },
  { value: 'closed',     label: 'Closed' },
]

export function IncidentListPage() {
  const navigate = useNavigate()
  const addToast = useUIStore((s) => s.addToast)
  const [searchParams, setSearchParams] = useSearchParams()

  // Page, page size, filter, search and sort live in the URL (#127, #128).
  const query = useMemo(() => parseListQuery(searchParams), [searchParams])
  const [searchInput, setSearchInput] = useState(query.search)

  const [showCreate, setShowCreate] = useState(false)
  const [deletingIncident, setDeletingIncident] = useState<Incident | null>(null)
  const deleteIncident = useDeleteIncident()
  const canDelete = usePermission('senior_analyst')
  const canBulkEdit = usePermission('analyst')

  // Bulk "Set source..." (#153). The selection covers the page on screen and
  // is cleared whenever the list changes (filter, search, sort, page).
  const [selected, setSelected] = useState<Map<string, Incident>>(new Map())
  const [showBulkSource, setShowBulkSource] = useState(false)
  const [bulkSource, setBulkSource] = useState<IncidentSource | ''>('')
  const [bulkOverwrite, setBulkOverwrite] = useState(false)
  const bulkSetSource = useBulkSetSource()
  const listKey = searchParams.toString()
  useEffect(() => { setSelected(new Map()) }, [listKey])

  const [newTitle, setNewTitle] = useState('')
  const [newSeverity, setNewSeverity] = useState<Severity>('high')
  const [newTemplateId, setNewTemplateId] = useState('')
  const [newSource, setNewSource] = useState<IncidentSource | ''>('')

  const { data, isLoading, isFetching } = useIncidents(toApiParams(query))
  const incidents = data?.data ?? []
  const total = data?.meta?.total ?? 0

  const allOnPageSelected = incidents.length > 0 && incidents.every((i) => selected.has(i.id))
  const selectedList = [...selected.values()]
  const bulkWillChange = selectedList.filter((i) => (bulkOverwrite ? i.source !== bulkSource : !i.source)).length

  function toggleSelected(incident: Incident) {
    setSelected((prev) => {
      const next = new Map(prev)
      if (next.has(incident.id)) next.delete(incident.id)
      else next.set(incident.id, incident)
      return next
    })
  }

  function toggleAllOnPage() {
    setSelected(allOnPageSelected ? new Map() : new Map(incidents.map((i) => [i.id, i])))
  }

  function openBulkSource() {
    setBulkSource('')
    setBulkOverwrite(false)
    setShowBulkSource(true)
  }

  async function handleBulkSource() {
    if (!bulkSource) return
    try {
      const result = await bulkSetSource.mutateAsync({
        ids: [...selected.keys()], source: bulkSource, overwrite: bulkOverwrite,
      })
      const n = result.updated
      const skippedNote = result.skipped ? ` (${result.skipped} already had one)` : ''
      addToast(`Set source on ${n} incident${n === 1 ? '' : 's'}${skippedNote}`, 'success')
      setShowBulkSource(false)
      setSelected(new Map())
    } catch (err) {
      addToast(`Failed to set source: ${getErrorMessage(err, 'unexpected server error')}`, 'error')
    }
  }

  const { data: allTemplates = [] } = useIncidentTemplates()
  const templates = allTemplates.filter((t) => !t.is_hidden)
  const createIncident = useCreateIncident()

  const updateQuery = useCallback(
    (patch: Partial<IncidentListQuery>, { replace = false } = {}) => {
      // Anything but a page change starts again from page 1.
      const next = { ...query, page: 1, ...patch }
      setSearchParams(toSearchParams(next), { replace })
    },
    [query, setSearchParams],
  )

  // "Back" from an incident returns to this view.
  useEffect(() => {
    rememberListQuery(searchParams.toString())
  }, [searchParams])

  // The URL changed from outside (back/forward, a link): follow it.
  useEffect(() => {
    setSearchInput(query.search)
  }, [query.search])

  // Search is debounced, and doesn't add a history entry per keystroke.
  useEffect(() => {
    if (searchInput.trim() === query.search) return
    const t = setTimeout(() => updateQuery({ search: searchInput.trim() }, { replace: true }), 300)
    return () => clearTimeout(t)
  }, [searchInput, query.search, updateQuery])

  // Past the last page (e.g. after deleting its only incident): go to the last page.
  useEffect(() => {
    if (!data || isFetching) return
    const lastPage = Math.max(1, Math.ceil(total / query.perPage))
    if (query.page > lastPage) updateQuery({ page: lastPage }, { replace: true })
  }, [data, isFetching, total, query.page, query.perPage, updateQuery])

  function handleSort(column: IncidentSortKey) {
    const order: SortOrder =
      query.sort === column ? (query.order === 'asc' ? 'desc' : 'asc') : FIRST_CLICK_ORDER[column]
    updateQuery({ sort: column, order })
  }

  async function handleDeleteConfirm() {
    if (!deletingIncident) return
    try {
      await deleteIncident.mutateAsync(deletingIncident.id)
      addToast('Incident deleted', 'success')
      setDeletingIncident(null)
    } catch {
      addToast('Failed to delete incident', 'error')
    }
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    if (!newTitle.trim() || !newSource) return
    try {
      const incident = await createIncident.mutateAsync({
        title: newTitle.trim(),
        severity: newSeverity,
        source: newSource,
        template_id: newTemplateId || undefined,
      })
      setShowCreate(false)
      setNewTitle('')
      setNewSeverity('high')
      setNewTemplateId('')
      setNewSource('')
      navigate(`/incidents/${incident.id}/timeline`)
    } catch {
      addToast('Failed to create incident', 'error')
    }
  }

  const filtered = query.status !== 'all' || query.search !== '' || query.source !== 'all'

  return (
    <AppShell>
      <div
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          background: 'var(--bg-base)',
        }}
      >
        {/* Header */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '24px 32px 16px',
            minHeight: 32,
            flexShrink: 0,
          }}
        >
          <h1
            style={{
              fontFamily: 'var(--font-sans)',
              fontWeight: 600,
              fontSize: 20,
              color: 'var(--text-primary)',
            }}
          >
            Incidents
          </h1>
          <Button variant="accent" size="sm" onClick={() => setShowCreate(true)}>
            <FaPlus size={12} aria-hidden="true" />
            New incident
          </Button>
        </div>

        {/* Filters */}
        <div
          style={{
            padding: '0 32px 16px',
            display: 'flex',
            gap: 12,
            alignItems: 'center',
            flexWrap: 'wrap',
            flexShrink: 0,
          }}
        >
          <div className="segmented" role="group" aria-label="Filter by status">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.value}
                type="button"
                onClick={() => updateQuery({ status: tab.value })}
                aria-pressed={query.status === tab.value}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <input
            type="search"
            className="form-input"
            placeholder="Search"
            aria-label="Search incidents"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            style={{ maxWidth: 240, height: 34, fontFamily: 'var(--font-sans)' }}
          />
          <div className="select-wrap" style={{ maxWidth: 240 }}>
            <select
              className="form-input"
              aria-label="Filter by source"
              value={query.source}
              onChange={(e) => updateQuery({ source: e.target.value as SourceFilter })}
              style={{ fontFamily: 'var(--font-sans)', height: 34, paddingTop: 0, paddingBottom: 0 }}
            >
              <option value="all">All sources</option>
              <option value="none">{SOURCE_NOT_RECORDED}</option>
              {INCIDENT_SOURCES.map((s) => (
                <option key={s} value={s}>{INCIDENT_SOURCE_LABELS[s]}</option>
              ))}
            </select>
          </div>
        </div>

        {/* Incident list */}
        <div className="incident-list" style={{ flex: 1, overflowY: 'auto', padding: '0 32px 32px' }}>
          {isLoading ? (
            <div className="flex justify-center py-16">
              <LoadingSpinner />
            </div>
          ) : incidents.length === 0 && !filtered ? (
            <EmptyState
              icon={FaBolt}
              title="No incidents"
              description="Create your first incident to get started."
              action={
                <Button variant="accent" onClick={() => setShowCreate(true)}>
                  <FaPlus size={12} aria-hidden="true" />
                  New incident
                </Button>
              }
            />
          ) : (
            <>
              {canBulkEdit && selected.size > 0 && (
                <div
                  role="region"
                  aria-label="Bulk actions"
                  style={{
                    display: 'flex', alignItems: 'center', gap: 12, padding: '8px 12px', marginBottom: 12,
                    border: '1px solid var(--border)', borderRadius: 'var(--radius-control)', background: 'var(--bg-elevated)', fontSize: 13,
                  }}
                >
                  <span style={{ fontVariantNumeric: 'tabular-nums', color: 'var(--text-primary)' }}>{selected.size} selected</span>
                  <Button variant="accent" size="sm" onClick={openBulkSource}>Set source&hellip;</Button>
                  <Button variant="ghost" size="sm" onClick={() => setSelected(new Map())}>Clear</Button>
                </div>
              )}
              <div className="incident-table">
              <IncidentListHeader
                query={query}
                onSort={handleSort}
                selection={canBulkEdit && incidents.length > 0 ? {
                  all: allOnPageSelected,
                  some: selected.size > 0,
                  onToggleAll: toggleAllOnPage,
                } : undefined}
              />
              {incidents.length === 0 ? (
                <p style={{ padding: '32px 0', textAlign: 'center', fontSize: 13, color: 'var(--text-muted)' }}>
                  No incidents match these filters.
                </p>
              ) : (
                <div
                  style={{ opacity: isFetching ? 0.6 : 1, transition: 'opacity var(--dur-fast) var(--ease)' }}
                  aria-busy={isFetching}
                >
                  {incidents.map((incident) => (
                    <IncidentRow
                      key={incident.id}
                      incident={incident}
                      onOpen={() => navigate(`/incidents/${incident.id}/timeline`)}
                      canDelete={canDelete}
                      onDeleteRequest={setDeletingIncident}
                      selectable={canBulkEdit}
                      selected={selected.has(incident.id)}
                      onToggle={toggleSelected}
                    />
                  ))}
                </div>
              )}
              </div>
              <div style={{ marginTop: 16 }}>
                <Pagination
                  page={query.page}
                  perPage={query.perPage}
                  total={total}
                  pageSizes={PAGE_SIZES}
                  onPageChange={(page) => updateQuery({ page })}
                  onPerPageChange={(perPage) => updateQuery({ perPage })}
                />
              </div>
            </>
          )}
        </div>
      </div>

      <Modal open={showBulkSource} title="Set source" onClose={() => setShowBulkSource(false)}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <p style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
            What triggered the investigation, for the {selected.size} selected incident{selected.size === 1 ? '' : 's'}.
          </p>
          <SourceSelect id="bulk-source" value={bulkSource} onChange={setBulkSource} required />
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={bulkOverwrite}
              onChange={(e) => setBulkOverwrite(e.target.checked)}
              style={{ accentColor: 'var(--accent)' }}
            />
            Also replace sources that are already set
          </label>
          {bulkSource && (
            <p role="status" style={{ fontSize: 13, color: 'var(--text-primary)' }}>
              {bulkWillChange === 0
                ? 'None of the selected incidents would change.'
                : `${bulkWillChange} incident${bulkWillChange === 1 ? '' : 's'} will be set to ${INCIDENT_SOURCE_LABELS[bulkSource]}.`}
              {!bulkOverwrite && selectedList.length > bulkWillChange && bulkWillChange > 0 &&
                ` ${selectedList.length - bulkWillChange} already have a source and stay as they are.`}
            </p>
          )}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <Button variant="ghost" onClick={() => setShowBulkSource(false)}>Cancel</Button>
            <Button
              variant="accent"
              onClick={handleBulkSource}
              disabled={!bulkSource || bulkWillChange === 0 || bulkSetSource.isPending}
            >
              {bulkSetSource.isPending ? 'Saving…' : 'Set source'}
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={!!deletingIncident} title="Delete incident" onClose={() => setDeletingIncident(null)}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <p style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
            Delete{' '}
            <strong style={{ color: 'var(--text-primary)' }}>
              {deletingIncident?.incident_ref}
            </strong>
            ? This will permanently remove all timeline entries, IOCs, tasks, and
            attachments. This cannot be undone.
          </p>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setDeletingIncident(null)}>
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

      {/* New incident modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New incident">
        <form onSubmit={handleCreate} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div>
            <label
              className="field-label"
            >
              Title
            </label>
            <input
              type="text"
              className="form-input"
              placeholder="e.g. Phishing campaign targeting finance team"
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              required
              autoFocus
            />
          </div>

          <div>
            <label
              className="field-label"
            >
              Severity
            </label>
            <div className="segmented" role="group" aria-label="Severity">
              {SEVERITIES.map((sev) => (
                <button
                  key={sev}
                  type="button"
                  onClick={() => setNewSeverity(sev)}
                  aria-pressed={newSeverity === sev}
                >
                  {SEVERITY_NAMES[sev]}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label
              htmlFor="new-incident-source"
              className="field-label"
            >
              Source
            </label>
            <SourceSelect id="new-incident-source" value={newSource} onChange={setNewSource} required />
          </div>

          <div>
            <label
              className="field-label"
            >
              Template (optional)
            </label>
            <div className="select-wrap">
              <select
                className="form-input"
                value={newTemplateId}
                onChange={(e) => setNewTemplateId(e.target.value)}
                style={{ fontFamily: 'var(--font-sans)' }}
              >
                <option value="">No template</option>
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </div>
          </div>

          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 8 }}>
            <Button variant="ghost" type="button" onClick={() => setShowCreate(false)}>
              Cancel
            </Button>
            <Button variant="accent" type="submit" loading={createIncident.isPending} disabled={!newTitle.trim() || !newSource}>
              Create incident
            </Button>
          </div>
        </form>
      </Modal>
    </AppShell>
  )
}
