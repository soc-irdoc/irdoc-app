import { useRef, useState, useEffect } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useTimeline } from '@/hooks/useTimeline'
import { AddEntryForm } from './AddEntryForm'
import { TimelineEntryCard } from './TimelineEntry'
import { TimelineFilters } from './TimelineFilters'
import { EditEntryModal } from './EditEntryModal'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { EmptyState } from '@/components/common/EmptyState'
import { getSocket } from '@/lib/websocket'
import { useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/apiClient'
import type { EntryType, TimelineEntry } from '@/types/timeline'
import { FaTimeline } from 'react-icons/fa6'

interface TimelinePageProps {
  incidentId: string
}

export function TimelinePage({ incidentId }: TimelinePageProps) {
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const [typeFilter, setTypeFilter] = useState<EntryType | 'all'>('all')
  const [editEntry, setEditEntry] = useState<TimelineEntry | null>(null)
  const qc = useQueryClient()

  const { data: entries = [], isLoading } = useTimeline(
    incidentId,
    typeFilter !== 'all' ? { entry_type: typeFilter } : undefined
  )

  // WebSocket: listen for real-time timeline updates (room join/leave handled by IncidentWorkspacePage)
  useEffect(() => {
    const socket = getSocket()

    const refresh = () => {
      qc.invalidateQueries({ queryKey: ['timeline', incidentId] })
      qc.invalidateQueries({ queryKey: ['evidence', incidentId] })
    }
    const handlers: Array<[string, () => void]> = [
      ['timeline:entry:added', refresh],
      ['timeline:entry:updated', refresh],
      ['timeline:entry:deleted', refresh],
    ]
    handlers.forEach(([event, handler]) => socket.on(event, handler))

    return () => {
      handlers.forEach(([event, handler]) => socket.off(event, handler))
    }
  }, [incidentId, qc])

  // ?entry=<id> (e.g. from the Evidence register, #150): show that entry.
  const [searchParams, setSearchParams] = useSearchParams()
  const focusEntryId = searchParams.get('entry')
  useEffect(() => {
    if (!focusEntryId || isLoading) return
    const el = document.getElementById(`entry-${focusEntryId}`)
    if (!el) {
      // Hidden by the type filter: clear it and try again on the next render.
      if (typeFilter !== 'all') setTypeFilter('all')
      return
    }
    el.scrollIntoView({ behavior: 'smooth', block: 'start' })
    el.classList.add('entry-highlight')
    const t = setTimeout(() => {
      el.classList.remove('entry-highlight')
      const next = new URLSearchParams(searchParams)
      next.delete('entry')
      setSearchParams(next, { replace: true })
    }, 2000)
    return () => clearTimeout(t)
  }, [focusEntryId, isLoading, entries, typeFilter, searchParams, setSearchParams])

  // Keyboard shortcut: N → focus add entry
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'n' && !e.ctrlKey && !e.metaKey && e.target === document.body) {
        e.preventDefault()
        inputRef.current?.focus()
      }
    }
    document.addEventListener('keydown', handler)
    return () => document.removeEventListener('keydown', handler)
  }, [])

  async function handleExportCSV() {
    const res = await apiClient.get(`/incidents/${incidentId}/timeline/export/csv`, {
      responseType: 'blob',
    })
    const url = URL.createObjectURL(res.data)
    const a = document.createElement('a')
    a.href = url
    a.download = `timeline-${incidentId}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <div style={{ flex: 1, overflowY: 'auto', padding: 24 }}>
        {/* Header */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            marginBottom: 16,
          }}
        >
          <h2
            style={{
              fontSize: 18,
              fontWeight: 600,
              display: 'flex',
              alignItems: 'baseline',
              gap: 8,
              color: 'var(--text-primary)',
            }}
          >
            Timeline
            <span style={{ color: 'var(--text-muted)', fontSize: 13, fontWeight: 400, fontVariantNumeric: 'tabular-nums' }}>
              {entries.length} {entries.length === 1 ? 'entry' : 'entries'}
            </span>
          </h2>
        </div>

        {/* Add Entry Form */}
        <AddEntryForm incidentId={incidentId} inputRef={inputRef} />

        {/* Filters */}
        <TimelineFilters
          active={typeFilter}
          onChange={setTypeFilter}
          onExportCSV={handleExportCSV}
        />

        {/* Timeline */}
        {isLoading ? (
          <div className="flex justify-center py-12">
            <LoadingSpinner />
          </div>
        ) : entries.length === 0 ? (
          <EmptyState
            icon={FaTimeline}
            title="No timeline entries"
            description='Add your first entry above or press "N" to focus the form.'
          />
        ) : (
          <div
            style={{
              position: 'relative',
            }}
          >
            {/* Timeline rail, through the centre of the 32px dots */}
            <div
              aria-hidden="true"
              style={{
                position: 'absolute',
                left: 15.5,
                top: 8,
                bottom: 0,
                width: 1,
                background: 'var(--border)',
              }}
            />
            {entries.map((entry) => (
              <TimelineEntryCard
                key={entry.id}
                entry={entry}
                incidentId={incidentId}
                onEditRequest={(e) => setEditEntry(e)}
              />
            ))}
          </div>
        )}
      </div>
      <EditEntryModal
        entry={editEntry}
        incidentId={incidentId}
        onClose={() => setEditEntry(null)}
      />
    </div>
  )
}
